"""A gateway client whose chat calls all ask for one replicate.

liulab-llms's ``Meter.chat`` takes a replicate, but a unit's own ``chat`` does not. So a pass that
wants a deliberate repeat runs on this client, and its kind needs no change. Closed questions are
sent as they are: the gateway takes no replicate of a judgment, so one already answered replays.
"""

from __future__ import annotations

from functools import partial

from labllm import Gateway, Meter


class ReplicateGateway(Gateway):
    """``gateway``, with every chat call of every meter it opens asking for ``replicate``."""

    def __init__(self, gateway: Gateway, replicate: int) -> None:
        # The same client in every other way: its address, its labels, its clock.
        vars(self).update(vars(gateway))
        self._replicate = replicate

    def meter(self, label: str, *, ceiling_usd: float, off_peak_only: bool = False) -> Meter:
        """Open a meter as liulab-llms does, its chat calls asking for the replicate."""
        opened = super().meter(label, ceiling_usd=ceiling_usd, off_peak_only=off_peak_only)
        opened.chat = partial(opened.chat, replicate=self._replicate)  # type: ignore[method-assign]
        return opened
