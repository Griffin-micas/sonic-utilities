"""
config synce ... : SyncE (Synchronous Ethernet) configuration CLI.
"""

import click

from utilities_common.cli import AliasedGroup, pass_db
from .validated_config_db_connector import ValidatedConfigDBConnector

#
# Helpers --------------------------------------------------------------------
#

# G.781 SSM quality-level codes (ssm-value-type in sonic-synce.yang)
SSM_VALUES = ['PRC', 'SSU-A', 'SSU-B', 'SEC', 'DNU',
              'PRS', 'STU', 'ST2', 'TNC', 'ST3E', 'ST3', 'SMC', 'PROV', 'DUS']

def _synce_update_clock(db, fld, val):
    """Sparse update on SYNCE_CLOCK|GLOBAL"""
    try:
        config_db = ValidatedConfigDBConnector(db.cfgdb)
        config_db.mod_entry('SYNCE_CLOCK', 'GLOBAL', {fld: val})
    except ValueError as e:
        ctx = click.get_current_context()
        ctx.fail("Invalid ConfigDB. Error: {}".format(e))

def _synce_update_port(db, port, fld, val):
    """Sparse update on SYNCE_PORT|<port>"""
    try:
        config_db = ValidatedConfigDBConnector(db.cfgdb)
        config_db.mod_entry('SYNCE_PORT', port, {fld: val})
    except ValueError as e:
        ctx = click.get_current_context()
        ctx.fail("Invalid ConfigDB. Error: {}".format(e))

def _synce_require_port(ctx, db, port):
    """Reject configuring a port that has not been added to ESMC processing."""
    if port not in db.cfgdb.get_table('SYNCE_PORT'):
        ctx.fail("SyncE source {} is not in the ESMC list; run 'config synce port add {}' first".format(port, port))

#
# 'synce' group ('config synce ...')
#
@click.group(cls=AliasedGroup, name='synce')
def synce():
    """Configure SyncE (Synchronous Ethernet)"""
    pass

#
# 'clock' group ('config synce clock ...')
#
@synce.group(cls=AliasedGroup, name='clock')
def synce_clock():
    """Configure SyncE global clock attributes"""
    pass

#
# 'mode' command ('config synce clock mode ...')
#
@synce_clock.command('mode', short_help="Set SyncE clock operation mode")
@click.argument('mode', metavar='<mode>', required=True, type=click.Choice(['disable', 'manual', 'auto']))
@click.argument('manual_port', metavar='[<interface_name>|external]', required=False)
@pass_db
def synce_clock_mode(db, mode, manual_port):
    """Set SyncE clock operation mode"""
    ctx = click.get_current_context()
    entry = dict(db.cfgdb.get_entry('SYNCE_CLOCK', 'GLOBAL'))

    if mode == 'manual':
        if not manual_port:
            ctx.fail("mode=manual requires an interface name or 'external'")
        entry['mode'] = 'manual'
        entry['manual_port'] = manual_port
    else:
        if manual_port:
            ctx.fail("mode={} does not take an interface argument (only manual does)".format(mode))
        entry['mode'] = mode
        # manual_port is only valid when mode=manual (YANG 'when'); drop it.
        entry.pop('manual_port', None)

    try:
        config_db = ValidatedConfigDBConnector(db.cfgdb)
        config_db.set_entry('SYNCE_CLOCK', 'GLOBAL', entry)
    except ValueError as e:
        ctx.fail("Invalid ConfigDB. Error: {}".format(e))

#
# 'pll-mode' command ('config synce clock pll-mode ...')
#
@synce_clock.command('pll-mode', short_help="Set SyncE PLL mode (not supported yet)")
@click.argument('pll_mode', metavar='<pll_mode>', required=True, type=click.Choice(['auto', 'hold', 'free']))
@pass_db
def synce_clock_pll_mode(db, pll_mode):
    """Set SyncE PLL operational mode"""
    _synce_update_clock(db, 'pll_mode', pll_mode)

#
# 'ssm-mode' command ('config synce clock ssm-mode ...')
#
@synce_clock.command('ssm-mode', short_help="Enable/disable SSM processing")
@click.argument('ssm_mode', metavar='<ssm_mode>', required=True, type=click.Choice(['enabled', 'disabled']))
@pass_db
def synce_clock_ssm_mode(db, ssm_mode):
    """Enable/disable SSM processing"""
    _synce_update_clock(db, 'ssm_mode', ssm_mode)

#
# 'switch-mode' command ('config synce clock switch-mode ...')
#
@synce_clock.command('switch-mode', short_help="Set clock source switch mode")
@click.argument('switch_mode', metavar='<switch_mode>', required=True, type=click.Choice(['revertive', 'non-revertive']))
@pass_db
def synce_clock_switch_mode(db, switch_mode):
    """Set clock source switch mode"""
    _synce_update_clock(db, 'switch_mode', switch_mode)

#
# 'network-type' command ('config synce clock network-type ...')
#
@synce_clock.command('network-type', short_help="Set network type (option-1|option-2)")
@click.argument('network_type', metavar='<network_type>', required=True, type=click.Choice(['option-1', 'option-2']))
@pass_db
def synce_clock_network_type(db, network_type):
    """Set SyncE network type. CONFIG_DB stores 1/2; the CLI uses option-1/option-2."""
    _synce_update_clock(db, 'network_type', '1' if network_type == 'option-1' else '2')

#
# 'esmc' group ('config synce clock esmc ...')
#
@synce_clock.group(cls=AliasedGroup, name='esmc')
def synce_clock_esmc():
    """Configure ESMC timers"""
    pass

#
# 'information-interval' command ('config synce clock esmc information-interval ...')
#
@synce_clock_esmc.command('information-interval', short_help="ESMC Information TX interval (1-60 s)")
@click.argument('interval', metavar='<interval>', required=True, type=click.IntRange(1, 60))
@pass_db
def synce_esmc_information_interval(db, interval):
    """Set the ESMC Information message TX interval (seconds)"""
    _synce_update_clock(db, 'information_interval', str(interval))

#
# 'holdoff-interval' command ('config synce clock esmc holdoff-interval ...')
#
@synce_clock_esmc.command('holdoff-interval', short_help="ESMC hold-off interval (1-300 s)")
@click.argument('interval', metavar='<interval>', required=True, type=click.IntRange(1, 300))
@pass_db
def synce_esmc_holdoff_interval(db, interval):
    """Set the ESMC hold-off interval (seconds)"""
    _synce_update_clock(db, 'holdoff_interval', str(interval))

#
# 'wait-to-restore-interval' command ('config synce clock esmc wait-to-restore-interval ...')
#
@synce_clock_esmc.command('wait-to-restore-interval', short_help="ESMC wait-to-restore interval (1-3600 s)")
@click.argument('interval', metavar='<interval>', required=True, type=click.IntRange(1, 3600))
@pass_db
def synce_esmc_wait_to_restore_interval(db, interval):
    """Set the ESMC wait-to-restore interval (seconds)"""
    _synce_update_clock(db, 'wait_to_restore_interval', str(interval))

#
# 'port' group ('config synce port ...')
#
@synce.group(cls=AliasedGroup, name='port')
def synce_port():
    """Configure SyncE ESMC ports"""
    pass

#
# 'add' command ('config synce port add ...')
#
@synce_port.command('add', short_help="Add a port (or external) to ESMC processing")
@click.argument('port_name', metavar='<port_name>|external', required=True)
@pass_db
def synce_port_add(db, port_name):
    """Add a port to ESMC processing"""
    ctx = click.get_current_context()
    if port_name != 'external' and port_name not in db.cfgdb.get_table('PORT'):
        ctx.fail("{} is not valid. Valid names [Ethernet]".format(port_name))
    if port_name in db.cfgdb.get_table('SYNCE_PORT'):
        ctx.fail("SyncE source {} is already configured".format(port_name))
    try:
        config_db = ValidatedConfigDBConnector(db.cfgdb)
        config_db.set_entry('SYNCE_PORT', port_name, {})
    except ValueError as e:
        ctx.fail("Invalid ConfigDB. Error: {}".format(e))

#
# 'del' command ('config synce port del ...')
#
@synce_port.command('del', short_help="Remove a port (or external) from ESMC processing")
@click.argument('port_name', metavar='<port_name>|external', required=True)
@pass_db
def synce_port_del(db, port_name):
    """Remove a port from ESMC processing"""
    ctx = click.get_current_context()
    _synce_require_port(ctx, db, port_name)
    try:
        config_db = ValidatedConfigDBConnector(db.cfgdb)
        config_db.set_entry('SYNCE_PORT', port_name, None)
    except ValueError as e:
        ctx.fail("Invalid ConfigDB. Error: {}".format(e))

#
# 'priority' command ('config synce port priority ...')
#
@synce_port.command('priority', short_help="Set Ethernet port priority (1-255)")
@click.argument('port_name', metavar='<port_name>', required=True)
@click.argument('priority', metavar='<priority>', required=True, type=click.IntRange(1, 255))
@pass_db
def synce_port_priority(db, port_name, priority):
    """Set the SyncE clock-selection priority for an Ethernet port"""
    ctx = click.get_current_context()
    _synce_require_port(ctx, db, port_name)
    _synce_update_port(db, port_name, 'priority', str(priority))

#
# 'ssm' command ('config synce port ssm ...')
#
@synce_port.command('ssm', short_help="Set Ethernet port SSM quality level")
@click.argument('port_name', metavar='<port_name>', required=True)
@click.argument('value', metavar='<value>', required=True, type=click.Choice(SSM_VALUES))
@pass_db
def synce_port_ssm(db, port_name, value):
    """Set the static SSM quality level for an Ethernet port"""
    ctx = click.get_current_context()
    _synce_require_port(ctx, db, port_name)
    _synce_update_port(db, port_name, 'ssm', value)

#
# 'max-out-ssm' command ('config synce port max-out-ssm ...')
#
@synce_port.command('max-out-ssm', short_help="Set global max transmit SSM quality level")
@click.argument('value', metavar='<value>', required=True, type=click.Choice(SSM_VALUES))
@pass_db
def synce_port_max_out_ssm(db, value):
    """Set the maximum transmit SSM quality level. This is a global cap stored in
    SYNCE_CLOCK|GLOBAL.max_out_ssm (no per-port value), despite the 'port' grouping."""
    _synce_update_clock(db, 'max_out_ssm', value)

#
# 'external' group ('config synce external ...')
#
@synce.group(cls=AliasedGroup, name='external')
def synce_external():
    """Configure the external clock source"""
    pass

#
# 'priority' command ('config synce external priority ...')
#
@synce_external.command('priority', short_help="Set external source priority (1-255)")
@click.argument('priority', metavar='<priority>', required=True, type=click.IntRange(1, 255))
@pass_db
def synce_external_priority(db, priority):
    """Set the SyncE clock-selection priority for the external source"""
    ctx = click.get_current_context()
    _synce_require_port(ctx, db, 'external')
    _synce_update_port(db, 'external', 'priority', str(priority))

#
# 'ssm' command ('config synce external ssm ...')
#
@synce_external.command('ssm', short_help="Set external source SSM quality level")
@click.argument('value', metavar='<value>', required=True, type=click.Choice(SSM_VALUES))
@pass_db
def synce_external_ssm(db, value):
    """Set the static SSM quality level for the external source"""
    ctx = click.get_current_context()
    _synce_require_port(ctx, db, 'external')
    _synce_update_port(db, 'external', 'ssm', value)
