"""Four-connected regions in a two-dimensional boolean image mask."""


def connected_regions(mask):
    """Yield (left, top, width, height, area) in scan order, without changing the frame."""
    import numpy as np

    # A zero border keeps left/right neighbours on the same row. Clear visited
    # pixels in the scratch buffer instead of storing a set of coordinate pairs.
    stride = mask.shape[1] + 2
    pixels = bytearray(np.pad(mask, 1).astype(np.uint8, order='C'))
    offsets = (-1, 1, -stride, stride)
    start = pixels.find(1)
    while start >= 0:
        pixels[start] = 0
        stack = [start]
        top, left = divmod(start, stride)
        bottom, right = top, left
        area = 0
        while stack:
            index = stack.pop()
            area += 1
            y, x = divmod(index, stride)
            left, right = min(left, x), max(right, x)
            bottom = max(bottom, y)
            for offset in offsets:
                neighbour = index + offset
                if pixels[neighbour]:
                    pixels[neighbour] = 0
                    stack.append(neighbour)
        yield left - 1, top - 1, right - left + 1, bottom - top + 1, area
        start = pixels.find(1, start + 1)
