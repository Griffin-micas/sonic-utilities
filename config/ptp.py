"""
config ptp ... : PTP (IEEE 1588v2) configuration CLI.
"""

import ipaddress

import click

from utilities_common.cli import AliasedGroup, pass_db
from .validated_config_db_connector import ValidatedConfigDBConnector

#
# Helpers --------------------------------------------------------------------
#

def _check_port_eligibility(ctx, db, ifname, transport):
    """Run the per-port physical-eligibility rules from Validation Rule Catalog
    against the given port and proposed network_transport."""

    # VLAN_MEMBER is only forbidden for routed transports. In SONiC every
    # physical port is normally an untagged member of the default VLAN, so
    # requiring absence from VLAN_MEMBER under l2 would reject typical
    # access-port topologies.
    if transport != "l2":
        for key in db.cfgdb.get_table('VLAN_MEMBER'):
            if isinstance(key, tuple) and len(key) == 2 and key[1] == ifname:
                ctx.fail("PTP port {} is a member of VLAN {}, PTP ports must not be VLAN members when transport is not l2 (PTP_ERR_PORT_IN_VLAN_MEMBER)".format(ifname, key[0]))

    for key in db.cfgdb.get_table('PORTCHANNEL_MEMBER'):
        if isinstance(key, tuple) and len(key) == 2 and key[1] == ifname:
            ctx.fail("PTP port {} is a member of PortChannel {}, PTP ports must not be PortChannel members (PTP_ERR_PORT_IN_PORTCHANNEL_MEMBER)".format(ifname, key[0]))

    # INTERFACE keys are 'Ethernet1' (admin row) and ('Ethernet1', '10.0.0.1/24')
    # for IP-bound rows. Only the latter form represents a configured IP.
    has_v4 = False
    has_v6 = False
    any_addr = False
    for key in db.cfgdb.get_table('INTERFACE'):
        if isinstance(key, tuple) and len(key) == 2 and key[0] == ifname:
            any_addr = True
            try:
                if ipaddress.ip_interface(key[1]).version == 4:
                    has_v4 = True
                else:
                    has_v6 = True
            except ValueError:
                continue

    if transport == 'l2' and any_addr:
        ctx.fail("network_transport=l2 but port {} has IP configured, l2 requires non-routed ports (PTP_ERR_L2_PORT_HAS_IP)".format(ifname))
    if transport == 'udpv4' and not has_v4:
        ctx.fail("network_transport=udpv4 but port {} has no IPv4 address configured (PTP_ERR_UDPV4_PORT_NO_IPV4)".format(ifname))
    if transport == 'udpv6' and not has_v6:
        ctx.fail("network_transport=udpv6 but port {} has no IPv6 address configured (PTP_ERR_UDPV6_PORT_NO_IPV6)".format(ifname))

def _ip_family(ip):
    """Return 4 / 6 for a bare IP address string, or None if unparseable."""
    try:
        return ipaddress.ip_address(ip).version
    except ValueError:
        return None

def _validate_catalog(ctx, db, clock, ports):
    """Run the CLI-side Validation Rule Catalog against the proposed post-change
    snapshot (clock dict, ports dict).

    Per-port eligibility rules (membership / transport / IP) are mode-independent,
    so they are enforced on every change to give the operator immediate feedback,
    even while PTP is administratively disabled. Port-count cardinality depends on
    the selected role (OC vs BC), which is unknown while mode=disable, so it is
    deferred until mode is ordinary-clock / boundary-clock (free staging).

    The unicast rules split by when they fire (see PTP_LLD §Validation Rule
    Catalog). The four config-state self-consistency checks
    (PTP_ERR_UNICAST_REQUIRES_UDP / PTP_ERR_MASTER_TABLE_REQUIRES_UNICAST /
    PTP_ERR_MASTER_PORT_HAS_UNICAST_MASTER / PTP_ERR_MASTER_IP_FAMILY_MISMATCH)
    are mode-independent and rejected immediately. PTP_ERR_UNICAST_NO_MASTER is
    instance-completeness like the OC/BC cardinality rules and is enforced only
    when mode != disable, so the recommended 'switch to unicast, then add a
    master on each role=auto port, then set mode' staging is not dead-locked."""

    transport = clock.get('network_transport', 'l2')
    cast_mode = clock.get('cast_mode', 'multicast')
    for ifname in sorted(ports.keys()):
        _check_port_eligibility(ctx, db, ifname, transport)

    # Unicast config-state self-consistency (mode-independent).
    if cast_mode == 'unicast' and transport == 'l2':
        ctx.fail("cast_mode=unicast is invalid with network_transport=l2; unicast requires udpv4 or udpv6 (PTP_ERR_UNICAST_REQUIRES_UDP)")
    for ifname in sorted(ports.keys()):
        masters = ports[ifname].get('unicast_master') or []
        if not masters:
            continue
        if cast_mode == 'multicast':
            ctx.fail("port {} has unicast master(s) configured but cast_mode=multicast; set 'config ptp clock transport (udpv4|udpv6) unicast' first, or remove the master table (PTP_ERR_MASTER_TABLE_REQUIRES_UNICAST)".format(ifname))
        if ports[ifname].get('role', 'auto') == 'master':
            ctx.fail("port {} has role=master but a unicast master is configured; a master-role port serves downstream and must not contact an upstream master, remove the master(s) or set role=auto (PTP_ERR_MASTER_PORT_HAS_UNICAST_MASTER)".format(ifname))
        for ip in masters:
            fam = _ip_family(ip)
            if (transport == 'udpv4' and fam != 4) or (transport == 'udpv6' and fam != 6):
                ctx.fail("unicast master {} on port {} does not match network_transport={} address family (PTP_ERR_MASTER_IP_FAMILY_MISMATCH)".format(ip, ifname, transport))

    mode = clock.get('mode', 'disable')
    if mode == 'disable':
        return

    n = len(ports)
    if mode == 'ordinary-clock' and n != 1:
        ctx.fail("mode=ordinary-clock requires exactly 1 PTP port, found {}: [{}] (PTP_ERR_OC_REQUIRES_ONE_PORT)".format(n, ", ".join(sorted(ports.keys()))))
    if mode == 'boundary-clock' and n < 2:
        ctx.fail("mode=boundary-clock requires at least 2 PTP ports, found {}: [{}] (PTP_ERR_BC_REQUIRES_TWO_PORTS)".format(n, ", ".join(sorted(ports.keys()))))

    # Unicast instance-completeness (mode-gated, like cardinality above).
    if cast_mode == 'unicast':
        for ifname in sorted(ports.keys()):
            masters = ports[ifname].get('unicast_master') or []
            if ports[ifname].get('role', 'auto') == 'auto' and not masters:
                ctx.fail("cast_mode=unicast: port {0} has role=auto but no unicast master; a role=auto port must list its upstream master(s) via 'config ptp port unicast-master add {0} <ip>', or be set role=master if it only serves downstream (PTP_ERR_UNICAST_NO_MASTER)".format(ifname))

def _ptp_update_clock(db, fld, val):
    """Sparse update on PTP_CLOCK|GLOBAL"""
    try:
        config_db = ValidatedConfigDBConnector(db.cfgdb)
        config_db.mod_entry('PTP_CLOCK', 'GLOBAL', {fld: val})
    except ValueError as e:
        ctx = click.get_current_context()
        ctx.fail("Invalid ConfigDB. Error: {}".format(e))

def _ptp_update_port(db, ifname, fld, val):
    """Sparse update on PTP_PORT|<ifname>"""
    try:
        config_db = ValidatedConfigDBConnector(db.cfgdb)
        config_db.mod_entry('PTP_PORT', ifname, {fld: val})
    except ValueError as e:
        ctx = click.get_current_context()
        ctx.fail("Invalid ConfigDB. Error: {}".format(e))

def _apply_clock_field(ctx, db, fld, val):
    """Stage the field on a clock snapshot, run the Catalog, then write."""
    _apply_clock_fields(ctx, db, {fld: val})

def _apply_clock_fields(ctx, db, fields):
    """Stage one or more clock fields together (so a single command's combined
    change is validated as one atomic snapshot), run the Catalog, then write.
    Used by 'config ptp clock transport', which sets network_transport and
    cast_mode in one shot."""
    clock = dict(db.cfgdb.get_entry('PTP_CLOCK', 'GLOBAL'))
    ports = {k: dict(v) for k, v in db.cfgdb.get_table('PTP_PORT').items()}
    clock.update(fields)
    _validate_catalog(ctx, db, clock, ports)
    for fld, val in fields.items():
        _ptp_update_clock(db, fld, val)

def _apply_port_field(ctx, db, ifname, fld, val):
    """Stage a per-port field on a ports snapshot, run the Catalog, then write."""
    clock = dict(db.cfgdb.get_entry('PTP_CLOCK', 'GLOBAL'))
    ports = {k: dict(v) for k, v in db.cfgdb.get_table('PTP_PORT').items()}
    ports.setdefault(ifname, {})[fld] = val
    _validate_catalog(ctx, db, clock, ports)
    _ptp_update_port(db, ifname, fld, val)

def _parse_udp6_scope(ctx, param, value):
    """Accept either decimal (0..15) or hex (0x0..0xf); store as 0xNN string."""
    if value is None:
        return None
    try:
        v = int(value, 0)
    except (TypeError, ValueError):
        ctx.fail("Invalid udp6-scope: must be 0..15 (decimal) or 0x0..0xf (hex)")
    if v < 0 or v > 15:
        ctx.fail("udp6-scope out of range: must be 0..15")
    return "0x{:02x}".format(v)

#
# 'ptp' group ('config ptp ...')
#
@click.group(cls=AliasedGroup, name='ptp')
def ptp():
    """Configure PTP (IEEE 1588v2)"""
    pass

#
# 'clock' group ('config ptp clock ...')
#
@ptp.group(cls=AliasedGroup, name='clock')
def clock():
    """Configure PTP global clock attributes"""
    pass

#
# 'mode' command ('config ptp clock mode ...')
#
@clock.command('mode', short_help="Set global clock mode")
@click.argument('mode', metavar='<mode>', required=True, type=click.Choice(['disable', 'ordinary-clock', 'boundary-clock']))
@pass_db
def clock_mode(db, mode):
    """Set global clock mode"""
    ctx = click.get_current_context()
    # Reverting to disable is always allowed (no Catalog preflight).
    if mode == 'disable':
        _ptp_update_clock(db, 'mode', mode)
        return
    _apply_clock_field(ctx, db, 'mode', mode)

#
# 'step-mode' command ('config ptp clock step-mode ...')
#
@clock.command('step-mode', short_help="Set global timestamp step mode")
@click.argument('step_mode', metavar='<step_mode>', required=True, type=click.Choice(['one-step', 'two-step']))
@pass_db
def clock_step_mode(db, step_mode):
    """Set global timestamp step mode"""
    _apply_clock_field(click.get_current_context(), db, 'step_mode', step_mode)

#
# 'domain' command ('config ptp clock domain ...')
#
@clock.command('domain', short_help="Set PTP domain number (0-127)")
@click.argument('domain', metavar='<domain>', required=True, type=click.IntRange(0, 127))
@pass_db
def clock_domain(db, domain):
    """Set PTP domain number"""
    _apply_clock_field(click.get_current_context(), db, 'domain_number', str(domain))

#
# 'priority1' command ('config ptp clock priority1 ...')
#
@clock.command('priority1', short_help="Set BMCA priority1 (0-255)")
@click.argument('priority1', metavar='<priority1>', required=True, type=click.IntRange(0, 255))
@pass_db
def clock_priority1(db, priority1):
    """Set BMCA priority1"""
    _apply_clock_field(click.get_current_context(), db, 'priority1', str(priority1))

#
# 'priority2' command ('config ptp clock priority2 ...')
#
@clock.command('priority2', short_help="Set BMCA priority2 (0-255)")
@click.argument('priority2', metavar='<priority2>', required=True, type=click.IntRange(0, 255))
@pass_db
def clock_priority2(db, priority2):
    """Set BMCA priority2"""
    _apply_clock_field(click.get_current_context(), db, 'priority2', str(priority2))

#
# 'transport' command ('config ptp clock transport ...')
#
@clock.command('transport', short_help="Set PTP network transport and cast mode")
@click.argument('transport', metavar='<transport>', required=True, type=click.Choice(['l2', 'udpv4', 'udpv6']))
@click.argument('cast_mode', metavar='[cast_mode]', required=False, type=click.Choice(['multicast', 'unicast']))
@pass_db
def clock_transport(db, transport, cast_mode):
    """Set PTP network transport plus optional cast mode (multicast|unicast).

    l2 accepts only multicast (the default if omitted); udpv4/udpv6 accept
    unicast or multicast (default multicast). Both fields are written together
    and the resulting PTP_PORT set is revalidated."""
    ctx = click.get_current_context()
    if cast_mode is None:
        cast_mode = 'multicast'
    # YANG must mirror; preflight here for a clearer message at the command.
    if transport == 'l2' and cast_mode == 'unicast':
        ctx.fail("cast_mode=unicast is invalid with network_transport=l2; unicast requires udpv4 or udpv6 (PTP_ERR_UNICAST_REQUIRES_UDP)")
    _apply_clock_fields(ctx, db, {'network_transport': transport, 'cast_mode': cast_mode})

#
# 'udp6-scope' command ('config ptp clock udp6-scope ...')
#
@clock.command('udp6-scope', short_help="Set IPv6 multicast scope (0..15 or 0x0..0xf)")
@click.argument('udp6_scope', metavar='<udp6_scope>', required=True, callback=_parse_udp6_scope)
@pass_db
def clock_udp6_scope(db, udp6_scope):
    """Set IPv6 multicast scope; only relevant when transport=udpv6"""
    _apply_clock_field(click.get_current_context(), db, 'udp6_scope', udp6_scope)

#
# 'client-only' command ('config ptp clock client-only ...')
#
@clock.command('client-only', short_help="Enable/disable clientOnly")
@click.argument('client_only', metavar='<client_only>', required=True, type=click.Choice(['enable', 'disable']))
@pass_db
def clock_client_only(db, client_only):
    """Enable/disable clientOnly (excludes the local clock from BMCA master candidacy)"""
    ctx = click.get_current_context()
    enabling = client_only == 'enable'

    # YANG must cross-checks; preflight here for clearer operator feedback.
    if enabling:
        clock_entry = db.cfgdb.get_entry('PTP_CLOCK', 'GLOBAL')
        if clock_entry.get('clock_source') == '1pps':
            ctx.fail("client-only=enable is invalid when clock-source=1pps, the 1pps grandmaster role requires client-only=disable")
        for ifname, port in sorted(db.cfgdb.get_table('PTP_PORT').items()):
            if port.get('role', 'auto') == 'master':
                ctx.fail("client-only=enable is invalid while port {} has role=master, set port role=auto first".format(ifname))

    _apply_clock_field(ctx, db, 'client_only', 'true' if enabling else 'false')

#
# 'clock-source' command ('config ptp clock clock-source ...')
#
@clock.command('clock-source', short_help="Select PTP or 1PPS time reference")
@click.argument('clock_source', metavar='<clock_source>', required=True, type=click.Choice(['ptp', '1pps']))
@pass_db
def clock_clock_source(db, clock_source):
    """Select time/phase reference: ptp (discipline from upstream) or 1pps (grandmaster)"""
    ctx = click.get_current_context()

    # YANG must cross-checks; preflight here for clearer operator feedback.
    if clock_source == '1pps':
        clock_entry = db.cfgdb.get_entry('PTP_CLOCK', 'GLOBAL')
        if clock_entry.get('client_only', 'true') == 'true':
            ctx.fail("clock-source=1pps is invalid when client-only=true, run 'config ptp clock client-only disable' first")
        for ifname, port in sorted(db.cfgdb.get_table('PTP_PORT').items()):
            if port.get('role', 'auto') == 'auto':
                ctx.fail("clock-source=1pps requires every PTP_PORT entry to have role=master, port {} currently has role=auto".format(ifname))

    _apply_clock_field(ctx, db, 'clock_source', clock_source)

#
# 'dataset-comparison' command ('config ptp clock dataset-comparison ...')
#
@clock.command('dataset-comparison', short_help="Set BMCA dataset comparison method")
@click.argument('dataset_comparison', metavar='<dataset_comparison>', required=True, type=click.Choice(['ieee1588', 'g.8275.x']))
@pass_db
def clock_dataset_comparison(db, dataset_comparison):
    """Set BMCA dataset comparison method"""
    _apply_clock_field(click.get_current_context(), db, 'dataset_comparison', dataset_comparison)

#
# 'delay-mechanism' command ('config ptp clock delay-mechanism ...')
#
@clock.command('delay-mechanism', short_help="Set delay measurement mechanism")
@click.argument('delay_mechanism', metavar='<delay_mechanism>', required=True, type=click.Choice(['e2e', 'p2p', 'auto']))
@pass_db
def clock_delay_mechanism(db, delay_mechanism):
    """Set delay measurement mechanism"""
    _apply_clock_field(click.get_current_context(), db, 'delay_mechanism', delay_mechanism)

#
# 'log-announce-interval' command ('config ptp clock log-announce-interval ...')
#
@clock.command('log-announce-interval', short_help="Set logAnnounceInterval (log2 seconds)")
@click.argument('log_announce_interval', metavar='<log_announce_interval>', required=True, type=click.IntRange(-128, 127))
@pass_db
def clock_log_announce_interval(db, log_announce_interval):
    """Set global default logAnnounceInterval(log2 seconds)"""
    _apply_clock_field(click.get_current_context(), db, 'log_announce_interval', str(log_announce_interval))

#
# 'announce-receipt-timeout' command ('config ptp clock announce-receipt-timeout ...')
#
@clock.command('announce-receipt-timeout', short_help="Set announceReceiptTimeout (announce intervals)")
@click.argument('announce_receipt_timeout', metavar='<announce_receipt_timeout>', required=True, type=click.IntRange(2, 255))
@pass_db
def clock_announce_receipt_timeout(db, announce_receipt_timeout):
    """Set global default announceReceiptTimeout"""
    _apply_clock_field(click.get_current_context(), db, 'announce_receipt_timeout', str(announce_receipt_timeout))

#
# 'log-sync-interval' command ('config ptp clock log-sync-interval ...')
#
@clock.command('log-sync-interval', short_help="Set logSyncInterval (log2 seconds)")
@click.argument('log_sync_interval', metavar='<log_sync_interval>', required=True, type=click.IntRange(-128, 127))
@pass_db
def clock_log_sync_interval(db, log_sync_interval):
    """Set global default logSyncInterval(log2 seconds)"""
    _apply_clock_field(click.get_current_context(), db, 'log_sync_interval', str(log_sync_interval))

#
# 'log-min-delay-req-interval' command ('config ptp clock log-min-delay-req-interval ...')
#
@clock.command('log-min-delay-req-interval', short_help="Set logMinDelayReqInterval (log2 seconds)")
@click.argument('log_min_delay_req_interval', metavar='<log_min_delay_req_interval>', required=True, type=click.IntRange(-128, 127))
@pass_db
def clock_log_min_delay_req_interval(db, log_min_delay_req_interval):
    """Set global default logMinDelayReqInterval(log2 seconds)"""
    _apply_clock_field(click.get_current_context(), db, 'log_min_delay_req_interval', str(log_min_delay_req_interval))

#
# 'log-min-pdelay-req-interval' command ('config ptp clock log-min-pdelay-req-interval ...')
#
@clock.command('log-min-pdelay-req-interval', short_help="Set logMinPdelayReqInterval (log2 seconds)")
@click.argument('log_min_pdelay_req_interval', metavar='<log_min_pdelay_req_interval>', required=True, type=click.IntRange(-128, 127))
@pass_db
def clock_log_min_pdelay_req_interval(db, log_min_pdelay_req_interval):
    """Set global default logMinPdelayReqInterval(log2 seconds)"""
    _apply_clock_field(click.get_current_context(), db, 'log_min_pdelay_req_interval', str(log_min_pdelay_req_interval))

#
# 'port' group ('config ptp port ...')
#
@ptp.group(cls=AliasedGroup, name='port')
def port():
    """Configure per-port PTP attributes"""
    pass

#
# 'add' command ('config ptp port add ...')
#
@port.command('add', short_help="Add a PTP member port")
@click.argument('ifname', metavar='<ifname>', required=True)
@pass_db
def port_add(db, ifname):
    """Add a PTP member port"""
    ctx = click.get_current_context()

    if ifname not in db.cfgdb.get_table('PORT'):
        ctx.fail("{} is not valid. Valid names [Ethernet]".format(ifname))
    if ifname in db.cfgdb.get_table('PTP_PORT'):
        ctx.fail("PTP port {} is already configured".format(ifname))

    clock = dict(db.cfgdb.get_entry('PTP_CLOCK', 'GLOBAL'))

    # In 1pps grandmaster mode every PTP port must be role=master; a port with
    # role=auto is invalid. Since master is the only legal role here, create the
    # port as role=master automatically instead of forcing a two-step add+role.
    # CONFIG_DB still records the real role, so there is no silent override.
    entry = {'role': 'master'} if clock.get('clock_source') == '1pps' else {}

    ports = {k: dict(v) for k, v in db.cfgdb.get_table('PTP_PORT').items()}
    ports[ifname] = dict(entry)
    # Eligibility (membership / transport) is validated for all ports including
    # this new one inside _validate_catalog regardless of mode; port-count
    # cardinality applies only when mode != disable.
    _validate_catalog(ctx, db, clock, ports)

    try:
        config_db = ValidatedConfigDBConnector(db.cfgdb)
        config_db.set_entry('PTP_PORT', ifname, entry)
    except ValueError as e:
        ctx.fail("Invalid ConfigDB. Error: {}".format(e))

    if entry.get('role') == 'master':
        click.echo("clock-source=1pps: {} added with role=master".format(ifname))

#
# 'del' command ('config ptp port del ...')
#
@port.command('del', short_help="Remove a PTP member port")
@click.argument('ifname', metavar='<ifname>', required=True)
@pass_db
def port_del(db, ifname):
    """Remove a PTP member port"""
    ctx = click.get_current_context()

    if ifname not in db.cfgdb.get_table('PTP_PORT'):
        ctx.fail("PTP port {} is not configured".format(ifname))

    clock = dict(db.cfgdb.get_entry('PTP_CLOCK', 'GLOBAL'))
    mode = clock.get('mode', 'disable')

    # A deletion can only newly break port-count cardinality; the remaining
    # ports' eligibility is unchanged. Cardinality applies only while an instance
    # is active (mode != disable); when disabled the removal is always allowed.
    if mode != 'disable':
        remaining = {k: v for k, v in db.cfgdb.get_table('PTP_PORT').items() if k != ifname}
        n = len(remaining)
        port_list = ", ".join(sorted(remaining.keys())) or "none"
        if mode == 'ordinary-clock' and n != 1:
            ctx.fail("Cannot remove {}: ordinary-clock would be left with {} PTP port(s) [{}], but ordinary-clock requires exactly 1; run 'config ptp clock mode disable' first (PTP_ERR_OC_REQUIRES_ONE_PORT)".format(ifname, n, port_list))
        if mode == 'boundary-clock' and n < 2:
            ctx.fail("Cannot remove {}: boundary-clock would be left with {} PTP port(s) [{}], but boundary-clock requires at least 2; run 'config ptp clock mode disable' first (PTP_ERR_BC_REQUIRES_TWO_PORTS)".format(ifname, n, port_list))

    try:
        config_db = ValidatedConfigDBConnector(db.cfgdb)
        config_db.set_entry('PTP_PORT', ifname, None)
    except ValueError as e:
        ctx.fail("Invalid ConfigDB. Error: {}".format(e))

#
# 'role' command ('config ptp port role ...')
#
@port.command('role', short_help="Set per-port role (auto|master)")
@click.argument('ifname', metavar='<ifname>', required=True)
@click.argument('role', metavar='<role>', required=True, type=click.Choice(['auto', 'master']))
@pass_db
def port_role(db, ifname, role):
    """Set per-port role"""
    ctx = click.get_current_context()

    if ifname not in db.cfgdb.get_table('PTP_PORT'):
        ctx.fail("PTP port {} is not configured".format(ifname))

    # YANG must cross-checks; preflight here for clearer operator feedback.
    clock_entry = db.cfgdb.get_entry('PTP_CLOCK', 'GLOBAL')
    if role == 'master' and clock_entry.get('client_only', 'true') == 'true':
        ctx.fail("role=master is invalid when client-only=true, run 'config ptp clock client-only disable' first")
    if role == 'auto' and clock_entry.get('clock_source') == '1pps':
        ctx.fail("role=auto is invalid when clock-source=1pps, every PTP port must have role=master in 1pps grandmaster mode")

    _apply_port_field(ctx, db, ifname, 'role', role)

#
# 'unicast-master' group ('config ptp port unicast-master ...')
#
@port.group(cls=AliasedGroup, name='unicast-master')
def unicast_master():
    """Manage a port's upstream unicast master IP list (cast_mode=unicast)"""
    pass

def _apply_unicast_master(ctx, db, ifname, masters):
    """Stage the new unicast_master list on a ports snapshot, run the Catalog,
    then write it. When the list becomes empty the leaf-list field is dropped
    but the PTP_PORT entry itself is kept."""
    clock = dict(db.cfgdb.get_entry('PTP_CLOCK', 'GLOBAL'))
    ports = {k: dict(v) for k, v in db.cfgdb.get_table('PTP_PORT').items()}
    entry = ports.setdefault(ifname, {})
    if masters:
        entry['unicast_master'] = masters
    else:
        entry.pop('unicast_master', None)
    _validate_catalog(ctx, db, clock, ports)
    try:
        config_db = ValidatedConfigDBConnector(db.cfgdb)
        if masters:
            config_db.mod_entry('PTP_PORT', ifname, {'unicast_master': masters})
        else:
            full = dict(db.cfgdb.get_entry('PTP_PORT', ifname))
            full.pop('unicast_master', None)
            config_db.set_entry('PTP_PORT', ifname, full)
    except ValueError as e:
        ctx.fail("Invalid ConfigDB. Error: {}".format(e))

@unicast_master.command('add', short_help="Add an upstream master IP to a PTP port")
@click.argument('ifname', metavar='<ifname>', required=True)
@click.argument('ip_address', metavar='<ip-address>', required=True)
@pass_db
def unicast_master_add(db, ifname, ip_address):
    """Add an upstream unicast master IP address to a PTP port"""
    ctx = click.get_current_context()
    if ifname not in db.cfgdb.get_table('PTP_PORT'):
        ctx.fail("PTP port {} is not configured".format(ifname))
    if _ip_family(ip_address) is None:
        ctx.fail("Invalid IP address: {}".format(ip_address))
    masters = list(db.cfgdb.get_entry('PTP_PORT', ifname).get('unicast_master') or [])
    if ip_address in masters:
        ctx.fail("unicast master {} is already configured on {}".format(ip_address, ifname))
    masters.append(ip_address)
    _apply_unicast_master(ctx, db, ifname, masters)

@unicast_master.command('del', short_help="Remove an upstream master IP from a PTP port")
@click.argument('ifname', metavar='<ifname>', required=True)
@click.argument('ip_address', metavar='<ip-address>', required=True)
@pass_db
def unicast_master_del(db, ifname, ip_address):
    """Remove an upstream unicast master IP address from a PTP port"""
    ctx = click.get_current_context()
    if ifname not in db.cfgdb.get_table('PTP_PORT'):
        ctx.fail("PTP port {} is not configured".format(ifname))
    masters = list(db.cfgdb.get_entry('PTP_PORT', ifname).get('unicast_master') or [])
    if ip_address not in masters:
        ctx.fail("unicast master {} is not configured on {}".format(ip_address, ifname))
    masters.remove(ip_address)
    _apply_unicast_master(ctx, db, ifname, masters)

#
# 'log-announce-interval' command ('config ptp port log-announce-interval ...')
#
@port.command('log-announce-interval', short_help="Override per-port logAnnounceInterval")
@click.argument('ifname', metavar='<ifname>', required=True)
@click.argument('log_announce_interval', metavar='<log_announce_interval>', required=True, type=click.IntRange(-128, 127))
@pass_db
def port_log_announce_interval(db, ifname, log_announce_interval):
    """Override logAnnounceInterval on this port"""
    ctx = click.get_current_context()
    if ifname not in db.cfgdb.get_table('PTP_PORT'):
        ctx.fail("PTP port {} is not configured".format(ifname))
    _apply_port_field(ctx, db, ifname, 'log_announce_interval', str(log_announce_interval))

#
# 'announce-receipt-timeout' command ('config ptp port announce-receipt-timeout ...')
#
@port.command('announce-receipt-timeout', short_help="Override per-port announceReceiptTimeout")
@click.argument('ifname', metavar='<ifname>', required=True)
@click.argument('announce_receipt_timeout', metavar='<announce_receipt_timeout>', required=True, type=click.IntRange(2, 255))
@pass_db
def port_announce_receipt_timeout(db, ifname, announce_receipt_timeout):
    """Override announceReceiptTimeout on this port"""
    ctx = click.get_current_context()
    if ifname not in db.cfgdb.get_table('PTP_PORT'):
        ctx.fail("PTP port {} is not configured".format(ifname))
    _apply_port_field(ctx, db, ifname, 'announce_receipt_timeout', str(announce_receipt_timeout))

#
# 'log-sync-interval' command ('config ptp port log-sync-interval ...')
#
@port.command('log-sync-interval', short_help="Override per-port logSyncInterval")
@click.argument('ifname', metavar='<ifname>', required=True)
@click.argument('log_sync_interval', metavar='<log_sync_interval>', required=True, type=click.IntRange(-128, 127))
@pass_db
def port_log_sync_interval(db, ifname, log_sync_interval):
    """Override logSyncInterval on this port"""
    ctx = click.get_current_context()
    if ifname not in db.cfgdb.get_table('PTP_PORT'):
        ctx.fail("PTP port {} is not configured".format(ifname))
    _apply_port_field(ctx, db, ifname, 'log_sync_interval', str(log_sync_interval))

#
# 'log-min-delay-req-interval' command ('config ptp port log-min-delay-req-interval ...')
#
@port.command('log-min-delay-req-interval', short_help="Override per-port logMinDelayReqInterval")
@click.argument('ifname', metavar='<ifname>', required=True)
@click.argument('log_min_delay_req_interval', metavar='<log_min_delay_req_interval>', required=True, type=click.IntRange(-128, 127))
@pass_db
def port_log_min_delay_req_interval(db, ifname, log_min_delay_req_interval):
    """Override logMinDelayReqInterval on this port"""
    ctx = click.get_current_context()
    if ifname not in db.cfgdb.get_table('PTP_PORT'):
        ctx.fail("PTP port {} is not configured".format(ifname))
    _apply_port_field(ctx, db, ifname, 'log_min_delay_req_interval', str(log_min_delay_req_interval))

#
# 'log-min-pdelay-req-interval' command ('config ptp port log-min-pdelay-req-interval ...')
#
@port.command('log-min-pdelay-req-interval', short_help="Override per-port logMinPdelayReqInterval")
@click.argument('ifname', metavar='<ifname>', required=True)
@click.argument('log_min_pdelay_req_interval', metavar='<log_min_pdelay_req_interval>', required=True, type=click.IntRange(-128, 127))
@pass_db
def port_log_min_pdelay_req_interval(db, ifname, log_min_pdelay_req_interval):
    """Override logMinPdelayReqInterval on this port"""
    ctx = click.get_current_context()
    if ifname not in db.cfgdb.get_table('PTP_PORT'):
        ctx.fail("PTP port {} is not configured".format(ifname))
    _apply_port_field(ctx, db, ifname, 'log_min_pdelay_req_interval', str(log_min_pdelay_req_interval))
