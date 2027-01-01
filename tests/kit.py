"""Home Assistant's test helpers, from whichever test kit matches the version under test.

From 2026.11 Home Assistant publishes its own kit, pytest-homeassistant, with every release and beta. The older kit
serves the versions before it, such as the one in requirements_test.txt. They cannot be installed together.
"""

try:
    from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed, mock_component
except ModuleNotFoundError:
    from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed, mock_component

__all__ = ["MockConfigEntry", "async_fire_time_changed", "mock_component"]
