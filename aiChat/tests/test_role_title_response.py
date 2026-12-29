"""The role picker needs the saved spelling as well as the configured title."""

import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from aichat.server.web_routes.identity import IdentityHandlers


class RoleTitleResponseTest(IsolatedAsyncioTestCase):
    async def test_configured_title_preserves_saved_spelling(self):
        handlers = SimpleNamespace(get_registry=lambda: None)
        with patch("aichat.common.role_labels._configured_titles", ("Boss",)), \
                patch("aichat.server.mcp_bridge.roles") as roles:
            roles.get.return_value = "Boß"
            response = await IdentityHandlers.get_configured_title(handlers, "boss")
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.body)
        self.assertEqual(data["title"], "Boss")
        self.assertEqual(data["actual_role"], "Boß")
