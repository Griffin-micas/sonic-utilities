"""
show ptp ... : PTP (IEEE 1588v2) status CLI.
"""

import click
from natsort import natsorted
from tabulate import tabulate

from utilities_common.cli import AliasedGroup, pass_db

#
# Defaults -------------------------------------------------------------------
#
# Single source of truth for the values clockcfgd / ptp4l fall back to when a
# field is absent from CONFIG_DB. These MUST stay in lockstep with the
# `default` statements in sonic-yang-models/yang-models/sonic-ptp.yang; the
# config views below surface them (annotated "(default)") so an operator can
# read the effective configuration without having explicitly set every field.
_PTP_CLOCK_DEFAULTS = {
    'mode': 'disable',
    'domain_number': '0',
    'priority1': '128',
    'priority2': '128',
    'network_transport': 'l2',
    'cast_mode': 'multicast',
    'udp6_scope': '14',  # only meaningful when network_transport=udpv6
    'dataset_comparison': 'ieee1588',
    'delay_mechanism': 'e2e',
    'log_announce_interval': '1',
    'announce_receipt_timeout': '3',
    'log_sync_interval': '0',
    'log_min_delay_req_interval': '0',
    'log_min_pdelay_req_interval': '0',
    'step_mode': 'two-step',
    'client_only': 'true',
    'clock_source': 'ptp',
}

# Per-port: only 'role' has a static default. The interval leaves have no YANG
# default -- when unset they inherit the PTP_CLOCK|GLOBAL value -- so they are
# left as N/A (i.e. "not overridden") rather than shown with a fixed default.
_PTP_PORT_DEFAULTS = {
    'role': 'auto',
}

# Column layout for `show ptp port config`: (display header, CONFIG_DB field),
# in the documented order.
_PORT_CONFIG_COLUMNS = [
    ('Role', 'role'),
    ('Ann Interval', 'log_announce_interval'),
    ('Ann Timeout', 'announce_receipt_timeout'),
    ('Sync Interval', 'log_sync_interval'),
    ('Delay Req Interval', 'log_min_delay_req_interval'),
    ('Pdelay Req Interval', 'log_min_pdelay_req_interval'),
    ('Unicast Master', 'unicast_master'),
]

def _eff(cfg, key):
    """Effective value of a PTP_CLOCK|GLOBAL field: the configured value, else
    the YANG default."""
    val = cfg.get(key)
    return val if val not in (None, '') else _PTP_CLOCK_DEFAULTS.get(key)

#
# Helpers --------------------------------------------------------------------
#

def _state_get(sdb, table, key):
    """Return the full hash at STATE_DB '<table>|<key>' as a dict (empty if absent)."""
    return sdb.get_all(sdb.STATE_DB, "{}|{}".format(table, key)) or {}

def _state_get_table(sdb, table):
    """Return every '<table>|<key>' as a dict keyed by the trailing key segment."""
    out = {}
    for full_key in sdb.keys(sdb.STATE_DB, "{}|*".format(table)) or []:
        _, _, key = full_key.partition('|')
        out[key] = sdb.get_all(sdb.STATE_DB, full_key) or {}
    return out

def _na(value):
    """Render missing values as 'N/A' uniformly."""
    return value if value not in (None, '') else 'N/A'

def _cell(value):
    """Render a table cell: leaf-list values (e.g. unicast_master) as a
    comma-separated string, everything else via _na."""
    if isinstance(value, list):
        return ', '.join(value) if value else 'N/A'
    return _na(value)

def _print_kv(items):
    """Render a list of (key, value) pairs aligned on the longest key."""
    if not items:
        return
    width = max(len(k) for k, _ in items)
    for k, v in items:
        click.echo("{:<{w}} : {}".format(k, _na(v), w=width))

def _print_kv_src(items):
    """Like _print_kv but each item is (key, value, is_default); default-sourced
    values are suffixed with ' (default)' so configured vs inherited is visible."""
    if not items:
        return
    width = max(len(k) for k, _, _ in items)
    for k, v, is_default in items:
        rendered = _na(v)
        if is_default and v not in (None, ''):
            rendered = "{} (default)".format(rendered)
        click.echo("{:<{w}} : {}".format(k, rendered, w=width))

def _onoff(client_only_val):
    """Render the boolean client_only field with the CLI's enable/disable
    vocabulary (matches `config ptp clock client-only enable|disable`)."""
    return 'enabled' if client_only_val == 'true' else 'disabled'

def _render_port_table(title, rows):
    """Print PTP_PORT* as a tabular view; one row per port, union of seen fields."""
    if not rows:
        click.echo("{} is empty.".format(title))
        return
    seen = {f for entry in rows.values() for f in entry.keys()}
    # Show the most operationally important column first, then the rest sorted.
    preferred = [f for f in ('port_state',) if f in seen]
    fields = preferred + sorted(seen - set(preferred))
    header = ['Port'] + fields
    body = []
    for ifname in natsorted(rows.keys()):
        entry = rows[ifname]
        body.append([ifname] + [_cell(entry.get(f)) for f in fields])
    click.echo(tabulate(body, header, tablefmt='simple', numalign='left', stralign='left'))

#
# 'ptp' group ('show ptp ...')
#
@click.group(cls=AliasedGroup, name='ptp')
def ptp():
    """Show PTP (IEEE 1588v2) status"""
    pass

#
# 'summary' command ('show ptp summary')
#
@ptp.command()
@pass_db
def summary(db):
    """Operator-oriented summary assembled from FEATURE / CONFIG_DB / STATE_DB"""
    sdb = db.db
    clock_cfg = db.cfgdb.get_entry('PTP_CLOCK', 'GLOBAL') or {}
    port_cfgs = db.cfgdb.get_table('PTP_PORT') or {}
    feature_entry = db.cfgdb.get_entry('FEATURE', 'clock') or {}
    validation = _state_get(sdb, 'PTP_VALIDATION_TABLE', 'GLOBAL')
    clock_state = _state_get(sdb, 'PTP_CLOCK_TABLE', 'GLOBAL')
    port_states = _state_get_table(sdb, 'PTP_PORT_TABLE')
    pps_state = _state_get(sdb, 'PTP_1PPS_TABLE', 'GLOBAL')

    clock_source = _eff(clock_cfg, 'clock_source')
    config_valid = validation.get('config_valid', 'n/a')

    rows = [
        ('Feature State', feature_entry.get('state', 'unknown')),
        ('Mode', _eff(clock_cfg, 'mode')),
        ('Instance Status', validation.get('instance_status', 'not-running')),
        ('Config Valid', config_valid),
    ]
    if config_valid == 'no':
        rows.append(('Config Invalid Reason', validation.get('config_invalid_reason')))

    port_list = ', '.join(natsorted(port_cfgs.keys()))
    rows.append(('Configured Ports',
                 "{} ({})".format(len(port_cfgs), port_list) if port_cfgs else '0'))
    rows.extend([
        ('Transport', "{} ({})".format(_eff(clock_cfg, 'network_transport'),
                                       _eff(clock_cfg, 'cast_mode'))),
        ('Domain', _eff(clock_cfg, 'domain_number')),
        ('Step Mode', _eff(clock_cfg, 'step_mode')),
        ('Client Only', _onoff(_eff(clock_cfg, 'client_only'))),
        ('Clock Source', clock_source),
    ])

    # 1PPS fields are only meaningful in grandmaster mode.
    if clock_source == '1pps':
        rows.extend([
            ('1PPS Present', pps_state.get('pps_present')),
            ('Lock Status', pps_state.get('lock_status')),
            ('UTC Offset', pps_state.get('utc_offset')),
        ])

    rows.extend([
        ('GM Present', clock_state.get('gm_present')),
        ('Grandmaster ID', clock_state.get('grandmaster_identity')),
        ('Clock Identity', clock_state.get('clock_identity')),
        ('Steps Removed', clock_state.get('steps_removed')),
        ('Offset From Master', clock_state.get('offset_from_master')),
        ('Mean Path Delay', clock_state.get('mean_path_delay')),
        ('PTP Time Scale', clock_state.get('ptp_time_scale')),
    ])

    # Per-port state aggregation.
    # Named buckets cover the operationally important ptp4l port states; any
    # other/transient state (INITIALIZING, PRE_MASTER, DISABLED, empty or an
    # unknown value) falls into 'other' so the buckets always reconcile with total.
    counts = {k: 0 for k in ('slave', 'uncalibrated', 'master', 'passive', 'listening', 'faulty', 'other')}
    upstream, downstream = [], []
    for ifname, fields in port_states.items():
        s = (fields.get('port_state') or '').lower()
        counts[s if s in counts else 'other'] += 1
        # SLAVE and the UNCALIBRATED state that precedes it both mean this port
        # is receiving upstream timing.
        if s in ('slave', 'uncalibrated'):
            upstream.append(ifname)
        elif s == 'master':
            downstream.append(ifname)

    rows.append(('Port States',
                 "total={}, slave={}, uncalibrated={}, master={}, passive={}, listening={}, faulty={}, other={}".format(
                     len(port_states), counts['slave'], counts['uncalibrated'], counts['master'],
                     counts['passive'], counts['listening'], counts['faulty'], counts['other'])))
    rows.append(('Upstream Port', ', '.join(natsorted(upstream)) if upstream else None))
    rows.append(('Downstream Ports', ', '.join(natsorted(downstream)) if downstream else None))

    click.echo("PTP Summary")
    click.echo("===========")
    click.echo("")
    _print_kv(rows)

#
# 'clock' group ('show ptp clock ...')
#
@ptp.group(cls=AliasedGroup, name='clock')
def clock():
    """Show PTP global clock attributes"""
    pass

#
# 'config' command ('show ptp clock config')
#
@clock.command('config', short_help="Show PTP_CLOCK|GLOBAL from CONFIG_DB")
@pass_db
def clock_config(db):
    """Show PTP_CLOCK|GLOBAL from CONFIG_DB. Unset fields are shown with their
    default value annotated '(default)' so the effective configuration is
    visible without every field having been set."""
    entry = db.cfgdb.get_entry('PTP_CLOCK', 'GLOBAL') or {}

    def field(key):
        """(value, is_default): configured value, else the YANG default."""
        v = entry.get(key)
        if v not in (None, ''):
            return v, False
        return _PTP_CLOCK_DEFAULTS.get(key), True

    rows = [
        ('Mode', *field('mode')),
        ('Step Mode', *field('step_mode')),
        ('Domain', *field('domain_number')),
        ('Priority1', *field('priority1')),
        ('Priority2', *field('priority2')),
    ]

    # Transport bundles network_transport + cast_mode (set together by
    # `config ptp clock transport`); flag it default only when neither is set.
    nt_v, nt_d = field('network_transport')
    cm_v, cm_d = field('cast_mode')
    rows.append(('Transport', '{} ({})'.format(nt_v, cm_v), nt_d and cm_d))
    # udp6_scope is only meaningful with network_transport=udpv6 (its YANG `when`).
    if nt_v == 'udpv6':
        rows.append(('UDP6 Scope', *field('udp6_scope')))

    rows.append(('Clock Source', *field('clock_source')))

    co_v, co_d = field('client_only')
    rows.append(('Client Only', _onoff(co_v), co_d))

    rows.extend([
        ('Dataset Comparison', *field('dataset_comparison')),
        ('Delay Mechanism', *field('delay_mechanism')),
        ('Log Announce Interval', *field('log_announce_interval')),
        ('Announce Receipt Timeout', *field('announce_receipt_timeout')),
        ('Log Sync Interval', *field('log_sync_interval')),
        ('Log Min Delay Req Interval', *field('log_min_delay_req_interval')),
        ('Log Min Pdelay Req Interval', *field('log_min_pdelay_req_interval')),
    ])

    click.echo("PTP Clock Configuration")
    click.echo("=======================")
    click.echo("")
    _print_kv_src(rows)

#
# 'state' command ('show ptp clock state')
#
@clock.command('state', short_help="Show PTP_CLOCK_TABLE|GLOBAL from STATE_DB")
@pass_db
def clock_state(db):
    """Show PTP_CLOCK_TABLE|GLOBAL from STATE_DB"""
    entry = _state_get(db.db, 'PTP_CLOCK_TABLE', 'GLOBAL')
    if not entry:
        click.echo("PTP_CLOCK_TABLE|GLOBAL is empty (ptp4l may not be running).")
        return
    _print_kv([(k, entry[k]) for k in natsorted(entry.keys())])

#
# 'port' group ('show ptp port ...')
#
@ptp.group(cls=AliasedGroup, name='port')
def port():
    """Show per-port PTP attributes"""
    pass

#
# 'config' command ('show ptp port config [<ifname>]')
#
@port.command('config', short_help="Show PTP_PORT|* from CONFIG_DB; optionally filter to one port")
@click.argument('ifname', metavar='[<ifname>]', required=False)
@pass_db
def port_config(db, ifname):
    """Show PTP_PORT|* from CONFIG_DB. Filter to a single port when <ifname> is
    given. Role falls back to its default; an interval column shows '-' when the
    port inherits the global value, and Unicast Master shows '-' when empty."""
    rows = db.cfgdb.get_table('PTP_PORT') or {}
    if ifname:
        if ifname not in rows:
            click.echo("PTP port {} is not configured.".format(ifname))
            return
        rows = {ifname: rows[ifname]}
    if not rows:
        click.echo("PTP_PORT is empty.")
        return

    header = ['Port'] + [h for h, _ in _PORT_CONFIG_COLUMNS]
    body = []
    for name in natsorted(rows.keys()):
        entry = rows[name]
        cells = [name]
        for _, key in _PORT_CONFIG_COLUMNS:
            val = entry.get(key)
            if key == 'role':
                cells.append(val if val not in (None, '') else _PTP_PORT_DEFAULTS['role'])
            elif key == 'unicast_master':
                cells.append(', '.join(val) if val else '-')
            else:  # interval overrides: '-' means inherit the global value
                cells.append(val if val not in (None, '') else '-')
        body.append(cells)

    click.echo("PTP Port Configuration")
    click.echo("======================")
    click.echo("")
    click.echo(tabulate(body, header, tablefmt='simple', numalign='left', stralign='left'))

#
# 'state' command ('show ptp port state [<ifname>]')
#
@port.command('state', short_help="Show PTP_PORT_TABLE|* from STATE_DB; optionally filter to one port")
@click.argument('ifname', metavar='[<ifname>]', required=False)
@pass_db
def port_state(db, ifname):
    """Show PTP_PORT_TABLE|* from STATE_DB. Filter to a single port when <ifname> is given."""
    rows = _state_get_table(db.db, 'PTP_PORT_TABLE')
    if ifname:
        if ifname not in rows:
            click.echo("PTP_PORT_TABLE|{} is empty.".format(ifname))
            return
        rows = {ifname: rows[ifname]}
    _render_port_table('PTP_PORT_TABLE', rows)

#
# '1pps' command ('show ptp 1pps')
#
@ptp.command('1pps', short_help="Show PTP_1PPS_TABLE|GLOBAL from STATE_DB")
@pass_db
def ptp_1pps(db):
    """Show PTP_1PPS_TABLE|GLOBAL from STATE_DB"""
    entry = _state_get(db.db, 'PTP_1PPS_TABLE', 'GLOBAL')
    if not entry:
        click.echo("PTP_1PPS_TABLE|GLOBAL is empty (clocksyncd may not be running).")
        return
    _print_kv([(k, entry[k]) for k in natsorted(entry.keys())])
