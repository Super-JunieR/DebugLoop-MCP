"""One stdio entry point for the five independently installable services."""

from itertools import chain

import debugloop_analysis
import debugloop_ci
import debugloop_device
import debugloop_gitlab
import debugloop_workflow
from debugloop_core import serve


def main() -> None:
    services = (
        debugloop_workflow,
        debugloop_analysis,
        debugloop_gitlab,
        debugloop_ci,
        debugloop_device,
    )
    serve("debugloop", chain.from_iterable(service.TOOLS for service in services))
