"""Expand deterministic workshop and dual-chip recipes against one shared depot."""

from collections import Counter
from graphlib import CycleError, TopologicalSorter
from typing import TypedDict

from ..errors import UpstreamFormat

LMD = '4001'
_ROOMS = {'WORKSHOP': ('workshopFormulas', {'F_EVOLVE', 'F_SKILL'}),
          'MANUFACTURE': ('manufactFormulas', {'F_ASC'})}


class Recipe(TypedDict):
    room: str
    yield_count: int
    costs: Counter[str]


class MaterialBalance(TypedDict):
    name: str
    direct: int
    required: int
    available: int
    credited: int
    missing: int


def amount(value, minimum=0):
    if type(value) is not int or value < minimum:
        raise UpstreamFormat('upstream_format: invalid training cost or recipe quantity')
    return value


def cost_list(rows):
    if not isinstance(rows, list):
        raise UpstreamFormat('upstream_format: expected a list of material costs')
    result = Counter()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('id'), str) or not row['id']:
            raise UpstreamFormat('upstream_format: invalid material ID')
        result[row['id']] += amount(row.get('count'), 1)
    return result


def _recipe(item, entry, building) -> Recipe | None:
    candidates = []
    for ref in entry.get('buildingProductList') or []:
        room = ref['roomType']
        if room not in _ROOMS:
            continue
        group, allowed = _ROOMS[room]
        row = building[group][str(ref['formulaId'])]
        if row.get('itemId') != item:
            raise UpstreamFormat(f'upstream_format: mismatched formula for {item}')
        # Chip exchange is reversible and loses materials. Never spend another class's chips.
        if row['formulaType'] not in allowed:
            continue
        costs = cost_list(row['costs'])
        if not costs:
            raise UpstreamFormat(f'upstream_format: empty recipe for {item}')
        if gold := amount(row.get('goldCost', 0)):
            costs[LMD] += gold
        candidates.append(Recipe(room=room, yield_count=amount(row['count'], 1), costs=costs))
    if len(candidates) > 1:
        raise UpstreamFormat(f'upstream_format: ambiguous recipe for {item}')
    return candidates[0] if candidates else None


def _dependencies(direct, catalog, building):
    graph = TopologicalSorter()
    recipes = {}
    pending = list(sorted(direct, reverse=True))
    while pending:
        item = pending.pop()
        if item in recipes:
            continue
        recipe = _recipe(item, catalog[item], building)
        recipes[item] = recipe
        ingredients = sorted(recipe['costs']) if recipe else []
        graph.add(item, *ingredients)
        pending.extend(ingredients)
    try:
        return recipes, list(graph.static_order())
    except CycleError as error:
        raise UpstreamFormat('upstream_format: cyclic training recipe') from error


def _craft_order(recipes, batches, order, stock, direct, catalog):
    # Reserve stock needed directly by operators. Simulate the remaining shared
    # inventory in dependency order, so siblings cannot both spend the same LMD.
    remaining = Counter(stock) - direct
    steps = []
    for item in order:
        if item not in batches:
            continue
        recipe = recipes[item]
        costs = recipe['costs']
        count = batches[item]
        possible = min(count, *(remaining[key] // n for key, n in costs.items()))
        for key, n in costs.items():
            remaining[key] -= possible * n
        produced = possible * recipe['yield_count']
        remaining[item] += max(0, produced - max(0, direct[item] - stock.get(item, 0)))
        steps.append({'id': item, 'name': catalog[item]['name'], 'room': recipe['room'], 'batches': count,
                      'produces': count * recipe['yield_count'], 'craftable_now': possible,
                      'ingredients': {key: n * count for key, n in costs.items()}})
    return steps


def balance(direct: Counter[str], stock, catalog, building):
    """Aggregate all parent demand before deducting any ingredient inventory."""
    recipes, order = _dependencies(direct, catalog, building)
    need = direct.copy()
    materials: dict[str, MaterialBalance] = {}
    shortages, batches = {}, {}
    for item in reversed(order):
        if not need[item]:
            continue
        available = stock.get(item, 0)
        credit = min(need[item], available)
        missing = need[item] - credit
        materials[item] = MaterialBalance(name=catalog[item]['name'], direct=direct[item], required=need[item],
                                          available=available, credited=credit, missing=missing)
        if not missing:
            continue
        recipe = recipes[item]
        if recipe is None:
            shortages[item] = missing
            continue
        size = recipe['yield_count']
        batches[item] = count = (missing + size - 1) // size
        for key, n in recipe['costs'].items():
            need[key] += n * count
    steps = _craft_order(recipes, batches, order, stock, direct, catalog)
    return materials, steps, shortages
