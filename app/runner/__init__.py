"""Helm runner: relay mode (M1). See maintainer/design/relay-plan.md."""

import os as _os

for _key, _value in list(_os.environ.items()):  # settings named AI_RULES_* before W-56 still work
    if _key.startswith("AI_RULES_") and "HELM_" + _key[len("AI_RULES_"):] not in _os.environ:
        _os.environ["HELM_" + _key[len("AI_RULES_"):]] = _value
