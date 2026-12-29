from collections import OrderedDict


def evict_if_full(store: OrderedDict, capacity: int) -> None:
    while len(store) > capacity:
        store.popitem(last=False)
