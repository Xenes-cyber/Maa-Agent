"""Read-only account budgeting. All data comes from existing local JSON."""

from ..battle.intel import table
from ..config import read_json
from ..contracts import ResourceCost, TrainingCosts, TrainingEstimate
from ..errors import UpstreamFormat
from .account import account_folder, inventory_counts, validate_facts
from .currency import inventory_reading
from .materials import LMD, amount, balance
from .training import read_plans
from .training_costs import OperatorCosts, Requirements


def _snapshots(key):
    folder = account_folder(key)
    roster = read_json(folder / 'roster.json')
    depot = read_json(folder / 'depot.json')
    if (roster.get('account', {}).get('key') != key or depot.get('account') != key
            or roster.get('scan_complete') is not True or depot.get('scan_complete') is not True
            or not isinstance(roster.get('operators'), list) or not isinstance(depot.get('items'), dict)):
        raise ValueError('Use complete roster and depot scans for the selected account')
    stock = inventory_counts(depot['items'])
    money, source, _ = inventory_reading('lmd', stock.get(LMD), depot.get('currency_observations', {}))
    if money is not None:
        if money < 0:
            raise ValueError('Invalid observed LMD')
        stock[LMD] = money
    return roster, depot, stock, source


def _project(plans, roster, characters, constants, modules):
    needs = Requirements()
    projections = {}
    for plan in plans:
        name = plan['operator']
        rows = [op for op in roster if op['name'] == name and op.get('own', True) is True
                and (not plan.get('operator_id') or op['id'] == plan['operator_id'])]
        if len(rows) != 1:
            needs.unknown(name, 'operator', 'missing_or_ambiguous')
            continue
        op = rows[0]
        key = op['id']
        char = characters.get(key)
        if not char or char.get('name') != name:
            needs.unknown(name, 'operator', 'game_data_mismatch')
            continue
        if op.get('special_training') or char.get('spTargetType') == 'ROGUE':
            needs.unknown(name, 'operator', 'special_training')
            continue
        if key not in projections:
            validate_facts({k: op[k] for k in ('elite', 'level', 'skill_level', 'masteries', 'modules')
                            if op.get(k) is not None})
            projections[key] = OperatorCosts(op, char, constants, modules, needs)
        projections[key].apply(plan)
    return needs


def _bounds(required, available, partial) -> ResourceCost:
    minimum = required - partial
    return {'required': required, 'available': available, 'credited': min(required, available),
            'missing': max(0, required - available), 'minimum_required': minimum,
            'minimum_missing': max(0, minimum - available)}


def _report(needs, stock, source, items, building) -> TrainingCosts:
    limited = needs.limited
    if any(int(n) != n for n in stock.values()):
        limited.add('depot_fraction')
    stock = {key: int(n) for key, n in stock.items()}
    materials, crafts, shortages = balance(needs.materials, stock, items['items'], building)
    money = _bounds(materials.get(LMD, {}).get('required', 0), stock.get(LMD, 0), needs.partial_lmd)
    if money['required'] and (source == 'depot_rounded' or LMD not in stock):
        limited.add('lmd')
    available = sum(stock.get(key, 0) * amount(entry['gainExp'], 1) for key, entry in items['expItems'].items())
    exp = _bounds(needs.experience, available, needs.partial_exp)
    if needs.unresolved:
        status = 'incomplete'
    elif (set(shortages) - {LMD} or exp['minimum_missing']
          or (money['minimum_missing'] and 'lmd' not in limited)):
        status = 'shortage'
    else:
        status = 'estimate' if limited else 'covered'
    return {'status': status, 'game_input': False, 'materials': materials, 'crafts': crafts,
            'experience': exp, 'lmd': {**money, 'source': source if LMD in stock else 'unobserved'},
            'shortages': shortages, 'unresolved': needs.unresolved, 'precision_limited': sorted(limited)}


def plan_training(source, key='current', directory=None) -> TrainingEstimate:
    plans, _ = read_plans(source, planning=True)
    return estimate_plans(plans, key, directory)


def estimate_plans(plans, key, directory=None) -> TrainingEstimate:
    """Budget the same validated plan that a caller has already read."""
    roster, depot, stock, lmd_source = _snapshots(key)
    need_modules = any('modules' in plan or any(step['kind'] == 'module' for step in plan.get('steps', []))
                       for plan in plans)
    try:
        modules = table('uniequip_table', directory)['equipDict'] if need_modules else {}
        needs = _project(plans, roster['operators'], table('character_table', directory),
                         table('gamedata_const', directory), modules)
        report = _report(needs, stock, lmd_source, table('item_table', directory), table('building_data', directory))
    except (KeyError, IndexError, TypeError, AttributeError) as error:
        raise UpstreamFormat(f'upstream_format: incomplete training data ({error})') from error
    return {'account': key, 'plan_count': len(plans), 'roster_at': roster.get('observed_at'),
            'depot_at': depot.get('observed_at'), **report}
