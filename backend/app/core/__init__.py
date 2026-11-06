__all__ = ["ServiceContainer", "build_container"]


def __getattr__(name):
    # Services import small core helpers too; avoid an eager container cycle.
    if name in __all__:
        from . import container
        return getattr(container, name)
    raise AttributeError(name)
