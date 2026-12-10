"""Put things that are joined, directly or through others, into groups.

Where it sits in a run: the passes that merge records (``curate/identical.py``
and ``curate/near.py``) give :func:`connected_components_from_edges` the
pairs of records that hold one test, and merge each group it gives into
one record (or leave a group of boreholes alone, whole). Be careful:
``tests/curate/test_small_pieces.py`` holds that the groups are numbered
from 1, in the order of the least thing of each group.
"""

from collections.abc import Iterable

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components


def connected_components_from_edges(
    edges: Iterable[tuple[int, int]],
) -> dict[int, int]:
    """Group the things that pairs join.

    Parameters
    ----------
    edges : Iterable[tuple[int, int]]
        Pairs of numbers of things that belong together, in either order;
        a pair may come twice, and a thing paired with itself says
        nothing.

    Returns
    -------
    dict[int, int]
        The group of each thing that is in a pair with another, as a
        number from 1. Things joined through a chain of pairs are in one
        group.
    """
    edge_list = [(a, b) for (a, b) in edges if a != b]
    if not edge_list:
        return {}
    nodes_sorted = sorted({n for pair in edge_list for n in pair})
    index_of = {n: i for i, n in enumerate(nodes_sorted)}
    rows = np.fromiter((index_of[a] for a, _ in edge_list), dtype=np.int64)
    cols = np.fromiter((index_of[b] for _, b in edge_list), dtype=np.int64)
    data = np.ones(len(edge_list), dtype=np.int8)
    n = len(nodes_sorted)
    graph = csr_matrix((data, (rows, cols)), shape=(n, n))
    _, labels = connected_components(graph, directed=False)
    return {node: int(label) + 1 for node, label in zip(nodes_sorted, labels)}
