"""
show synce ... : SyncE (Synchronous Ethernet) status CLI.
"""

import click
from natsort import natsorted
from tabulate import tabulate

from utilities_common.cli import AliasedGroup, pass_db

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

def _print_kv(items):
    """Render a list of (key, value) pairs aligned on the longest key."""
    if not items:
        return
    width = max(len(k) for k, _ in items)
    for k, v in items:
        click.echo("{:<{w}} : {}".format(k, _na(v), w=width))

def _network_type_display(value):
    """CONFIG_DB stores network_type as 1/2; present it as option-1/option-2."""
    return {'1': 'option-1', '2': 'option-2'}.get(value, value)

def _render_port_table(title, rows):
    """Print SYNCE_PORT* as a tabular view; one row per port, union of seen fields."""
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
        body.append([ifname] + [_na(entry.get(f)) for f in fields])
    click.echo(tabulate(body, header, tablefmt='simple', numalign='left', stralign='left'))

#
# 'synce' group ('show synce ...')
#
@click.group(cls=AliasedGroup, name='synce')
def synce():
    """Show SyncE (Synchronous Ethernet) status"""
    pass

#
# 'summary' command ('show synce summary')
#
@synce.command('summary', short_help="Operator-oriented SyncE summary")
@pass_db
def synce_summary(db):
    """Operator-oriented summary assembled from FEATURE / CONFIG_DB / STATE_DB"""
    sdb = db.db
    clock_cfg = db.cfgdb.get_entry('SYNCE_CLOCK', 'GLOBAL') or {}
    port_cfgs = db.cfgdb.get_table('SYNCE_PORT') or {}
    feature_entry = db.cfgdb.get_entry('FEATURE', 'clock') or {}
    clock_state = _state_get(sdb, 'SYNCE_CLOCK_TABLE', 'GLOBAL')

    rows = [
        ('Feature State', feature_entry.get('state', 'unknown')),
        ('Clock Mode', clock_cfg.get('mode', 'disable')),
        ('PLL Mode', clock_cfg.get('pll_mode', 'auto')),
        ('SSM Mode', clock_cfg.get('ssm_mode', 'disabled')),
        ('Switch Mode', clock_cfg.get('switch_mode', 'revertive')),
        ('Network Type', _network_type_display(clock_cfg.get('network_type', '1'))),
        ('Configured Ports', str(len(port_cfgs))),
        ('Selected Source', clock_state.get('selected_source')),
        ('Selected SSM', clock_state.get('selected_ssm')),
        ('Lock Status', clock_state.get('lock_status')),
    ]

    click.echo("SyncE Summary")
    click.echo("=============")
    click.echo("")
    _print_kv(rows)

#
# 'clock' group ('show synce clock ...')
#
@synce.group(cls=AliasedGroup, name='clock')
def synce_clock():
    """Show SyncE global clock attributes"""
    pass

#
# 'config' command ('show synce clock config')
#
@synce_clock.command('config', short_help="Show SYNCE_CLOCK|GLOBAL from CONFIG_DB")
@pass_db
def synce_clock_config(db):
    """Show SYNCE_CLOCK|GLOBAL from CONFIG_DB"""
    entry = dict(db.cfgdb.get_entry('SYNCE_CLOCK', 'GLOBAL') or {})
    if not entry:
        click.echo("SYNCE_CLOCK|GLOBAL is not configured.")
        return
    if 'network_type' in entry:
        entry['network_type'] = _network_type_display(entry['network_type'])
    _print_kv([(k, entry[k]) for k in natsorted(entry.keys())])

#
# 'state' command ('show synce clock state')
#
@synce_clock.command('state', short_help="Show SYNCE_CLOCK_TABLE|GLOBAL from STATE_DB")
@pass_db
def synce_clock_state(db):
    """Show SYNCE_CLOCK_TABLE|GLOBAL from STATE_DB"""
    entry = _state_get(db.db, 'SYNCE_CLOCK_TABLE', 'GLOBAL')
    if not entry:
        click.echo("SYNCE_CLOCK_TABLE|GLOBAL is empty (esmcd may not be running).")
        return
    _print_kv([(k, entry[k]) for k in natsorted(entry.keys())])

#
# 'port' group ('show synce port ...')
#
@synce.group(cls=AliasedGroup, name='port')
def synce_port():
    """Show per-port SyncE attributes"""
    pass

#
# 'config' command ('show synce port config [<port_name>]')
#
@synce_port.command('config', short_help="Show SYNCE_PORT|* from CONFIG_DB; optionally filter to one port")
@click.argument('port_name', metavar='[<port_name>|external]', required=False)
@pass_db
def synce_port_config(db, port_name):
    """Show SYNCE_PORT|* from CONFIG_DB. Filter to a single source when <port_name> is given."""
    rows = db.cfgdb.get_table('SYNCE_PORT') or {}
    if port_name:
        if port_name not in rows:
            click.echo("SyncE source {} is not configured.".format(port_name))
            return
        rows = {port_name: rows[port_name]}
    _render_port_table('SYNCE_PORT', rows)

#
# 'state' command ('show synce port state [<port_name>]')
#
@synce_port.command('state', short_help="Show SYNCE_PORT_TABLE|* from STATE_DB; optionally filter to one port")
@click.argument('port_name', metavar='[<port_name>|external]', required=False)
@pass_db
def synce_port_state(db, port_name):
    """Show SYNCE_PORT_TABLE|* from STATE_DB. Filter to a single source when <port_name> is given."""
    rows = _state_get_table(db.db, 'SYNCE_PORT_TABLE')
    if port_name:
        if port_name not in rows:
            click.echo("SYNCE_PORT_TABLE|{} is empty.".format(port_name))
            return
        rows = {port_name: rows[port_name]}
    _render_port_table('SYNCE_PORT_TABLE', rows)
