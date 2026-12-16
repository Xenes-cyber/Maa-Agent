"""Assign different operators to squad positions, minimizing the whole squad's cost."""
from ..errors import UpstreamFormat


def assign(rows, rank):
    """Return one choice per row, or None for an unfillable position.

    Lexicographic ranks sum across positions. Give each earlier component more
    weight than all later ones combined, with a private last resort per row.
    """
    n = len(rows)
    if n > 64:
        raise UpstreamFormat('Too many operator positions in one strategy')
    names = {}
    choices = []
    bounds = []
    for row in rows:
        by_name = {}
        for order, option in enumerate(row):
            column = names.setdefault(option['name'], len(names) + 1)
            cost = (*rank(option), order)
            if column not in by_name or cost < by_name[column][0]:
                by_name[column] = (cost, option)
            if not bounds:
                bounds = [0] * len(cost)
            for i, value in enumerate(cost):
                bounds[i] = max(bounds[i], int(value))
        choices.append(by_name)

    def encode(cost):
        total = 0
        for highest, value in zip(bounds, cost, strict=True):
            total = total * (n * highest + 1) + int(value)
        return total

    unavailable = n * encode(bounds) + 1
    weights = [{**{j: encode(cost) for j, (cost, _) in row.items()}, len(names) + i: unavailable}
               for i, row in enumerate(choices, 1)]
    # Shortest augmenting paths (Hungarian algorithm). Column 0 is the
    # temporary root. A free column always exists via the private fallback.
    owners, prices, potentials = {}, {}, [0] * (n + 1)
    for position in range(1, n + 1):
        owners[0] = position
        column = 0
        visited, distances, previous = set(), {}, {}
        while column in owners:
            visited.add(column)
            i = owners[column]
            for j, cost in weights[i - 1].items():
                if j in visited:
                    continue
                delta = cost - potentials[i] - prices.get(j, 0)
                if j not in distances or delta < distances[j]:
                    distances[j], previous[j] = delta, column
            column = min(distances, key=distances.__getitem__)
            step = distances.pop(column)
            for j in visited:
                potentials[owners[j]] += step
                prices[j] = prices.get(j, 0) - step
            for j in distances:
                distances[j] -= step
        while column:
            owners[column] = owners[previous[column]]
            column = previous[column]

    result = [None] * n
    for column, position in owners.items():
        if column in choices[position - 1]:
            result[position - 1] = choices[position - 1][column][1]
    return result


def short_positions(rows, rank):
    """Return the unfilled positions and groups competing for those same people."""
    selected = assign(rows, rank)
    owner = {op['name']: i for i, op in enumerate(selected) if op}
    short = {i for i, op in enumerate(selected) if not op}
    queue = list(short)
    while queue:
        for op in rows[queue.pop()]:
            other = owner.get(op['name'])
            if other is not None and other not in short:
                short.add(other)
                queue.append(other)
    return short


def alternatives(rows, rank, limit):
    """Partition on substitute choices only, leaving all author groups free to rearrange."""
    import heapq
    from itertools import count

    serial = count()
    queue = []
    positions = [i for i, options in enumerate(rows) if any('replaces' in op for op in options)]

    def push(options, first):
        chosen = assign(options, rank)
        if all(chosen):
            cost = tuple(map(sum, zip(*(rank(op) for op in chosen), strict=True)))
            heapq.heappush(queue, (cost, next(serial), options, first, chosen))

    push(rows, 0)
    minimum = None
    for attempt in range(limit):
        if not queue:
            break
        _, _, options, first, chosen = heapq.heappop(queue)
        count_changed = sum('replaces' in op for op in chosen)
        if minimum is not None and count_changed > minimum:
            break
        minimum = count_changed
        yield chosen
        if attempt + 1 >= limit:
            break
        prefix = list(options)
        for i in range(first, len(positions)):
            pos = positions[i]
            other = list(prefix)
            other[pos] = [op for op in options[pos] if op['name'] != chosen[pos]['name']]
            if other[pos]:
                push(other, i)
            prefix[pos] = [chosen[pos]]
