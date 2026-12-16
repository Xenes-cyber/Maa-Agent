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
