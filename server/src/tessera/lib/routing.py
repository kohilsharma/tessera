"""Express path matching, without changing the case of captured record identifiers."""

import re

from fastapi.routing import APIRoute


class ExpressRoute(APIRoute):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.path_regex = re.compile(self.path_regex.pattern, re.IGNORECASE)
        if "GET" in self.methods:
            self.methods.add("HEAD")

    def matches(self, scope):
        if scope["type"] == "http":
            match = self.path_regex.match(scope["path"])
            if match:
                # Included routers compile a fresh regex; give it canonical literals, not lowercased ids.
                scope = {**scope, "path": self.path_format.format(**match.groupdict())}
        return super().matches(scope)
