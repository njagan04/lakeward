from collections.abc import Callable

from lakeward_adf import schemas
from lakeward_adf.tools import (
    data_flows,
    datasets,
    factories,
    global_parameters,
    history,
    integration_runtimes,
    linked_services,
    pipelines,
    triggers,
)

# Every tool in schemas.TOOLS maps to the function of the same name in one of these modules.
# A tool with no implementation, or two, fails at import instead of at call time.
_MODULES = (
    factories,
    pipelines,
    linked_services,
    integration_runtimes,
    triggers,
    datasets,
    data_flows,
    global_parameters,
    history,
)


def _implementation(name: str) -> Callable[..., dict]:
    found = {getattr(m, name) for m in _MODULES if hasattr(m, name)}
    if len(found) != 1:
        raise ImportError(f"tool {name!r} has {len(found)} implementations")
    return found.pop()


TOOL_REGISTRY: dict[str, Callable[..., dict]] = {t.name: _implementation(t.name) for t in schemas.TOOLS}
