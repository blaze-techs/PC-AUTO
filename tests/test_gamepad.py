"""Virtual gamepad: .vcd import, bindings and pad actions."""
import pytest

from pcauto.core.actions import Action
from pcauto.core.backend import DryRunBackend
from pcauto.core.executor import Executor
from pcauto.core.gamepad import Gamepad, PadProfile, XINPUT_BUTTONS

# Shape of a Virtual Controller .vcd profile (keys are Windows virtual-key codes,
# button values are XInput masks, hat direction is Modifier - 1).
VCD = """
System.Version = 4210
IO.Virtual.vXbox360.Enabled = TRUE
Binding.Count = 5
Binding.Bind0.Input.Device.Number = 0
Binding.Bind0.Input.Device.DeviceType = 1
Binding.Bind0.Input.Device.Name = "Keyboard"
Binding.Bind0.Input.Control = 1
Binding.Bind0.Input.Modifier = 1
Binding.Bind0.Input.Number = 106
Binding.Bind0.Output.Device.Number = 1
Binding.Bind0.Output.Device.DeviceType = 5
Binding.Bind0.Output.Device.Name = "vXbox 1"
Binding.Bind0.Output.Control = 1
Binding.Bind0.Output.Modifier = 1
Binding.Bind0.Output.Number = 4096
Binding.Bind1.Input.Device.Name = "Keyboard"
Binding.Bind1.Input.Control = 1
Binding.Bind1.Input.Number = 104
Binding.Bind1.Output.Device.Name = "vXbox 1"
Binding.Bind1.Output.Control = 3
Binding.Bind1.Output.Modifier = 2
Binding.Bind1.Output.Number = 1
Binding.Bind2.Input.Device.Name = "Keyboard"
Binding.Bind2.Input.Control = 1
Binding.Bind2.Input.Number = 98
Binding.Bind2.Output.Device.Name = "vXbox 1"
Binding.Bind2.Output.Control = 3
Binding.Bind2.Output.Modifier = 3
Binding.Bind2.Output.Number = 1
Binding.Bind3.Input.Device.Name = "Mouse"
Binding.Bind3.Input.Control = 1
Binding.Bind3.Input.Number = 1
Binding.Bind3.Output.Device.Name = "vXbox 1"
Binding.Bind3.Output.Control = 1
Binding.Bind3.Output.Number = 8192
Binding.Bind4.Input.Device.Name = "Keyboard"
Binding.Bind4.Input.Control = 1
Binding.Bind4.Input.Number = 100
Binding.Bind4.Output.Device.Name = "vJoy 1"
Binding.Bind4.Output.Control = 1
Binding.Bind4.Output.Number = 256
"""


def test_vcd_import_maps_buttons_and_hat():
    profile = PadProfile.from_vcd(VCD, name="test")
    pairs = {(b.vk, b.kind, b.value) for b in profile.bindings}
    assert (106, "button", "a") in pairs        # numpad* -> A
    assert (104, "dpad", "up") in pairs         # numpad8 -> hat up
    assert (98, "dpad", "down") in pairs        # numpad2 -> hat down
    # only keyboard -> vXbox bindings are imported
    assert all(b.vk in {106, 104, 98} for b in profile.bindings)
    assert len(profile.bindings) == 3


def test_vcd_import_dedupes_press_and_release_pairs():
    doubled = VCD.replace("Binding.Bind1.Output.Modifier = 2", "Binding.Bind1.Output.Modifier = 2")
    once = PadProfile.from_vcd(VCD)
    twice = PadProfile.from_vcd(doubled + doubled.split("Binding.Count")[1])
    assert len(once.bindings) == len(twice.bindings)


def test_profile_roundtrip_json():
    profile = PadProfile.from_vcd(VCD, name="jump")
    restored = PadProfile.from_dict(profile.to_dict())
    assert restored.name == "jump"
    assert [(b.vk, b.kind, b.value) for b in restored.bindings] == \
           [(b.vk, b.kind, b.value) for b in profile.bindings]


def test_profile_load_from_file(tmp_path):
    path = tmp_path / "pad.vcd"
    path.write_text(VCD)
    profile = PadProfile.load(str(path))
    assert profile.name == "pad"
    assert "numpad*->a" in profile.describe()


def test_handle_key_routes_through_profile():
    pad = Gamepad(force="dry")
    pad.apply_profile(PadProfile.from_vcd(VCD))
    assert pad.handle_key(106, True) == "numpad* down -> a"
    assert "a" in pad.status()["buttons"]
    pad.handle_key(106, False)
    assert "a" not in pad.status()["buttons"]
    pad.handle_key(104, True)
    assert "dpad_up" in pad.status()["buttons"]
    pad.handle_key(98, True)                      # new hat direction replaces the old
    assert pad.status()["buttons"].count("dpad_up") == 0
    assert "dpad_down" in pad.status()["buttons"]


def test_handle_key_ignores_unknown_key():
    pad = Gamepad(force="dry")
    pad.apply_profile(PadProfile.from_vcd(VCD))
    assert pad.handle_key(65, True) is None


def test_buttons_sticks_triggers():
    pad = Gamepad(force="dry")
    assert pad.button("a").startswith("press")
    assert pad.status()["buttons"] == ["a"]
    pad.button("a", pressed=False)
    assert pad.status()["buttons"] == []
    pad.stick("left", 2.0, -2.0)                  # clamped
    assert pad.status()["left_stick"] == [1.0, -1.0]
    pad.trigger("rt", 1.7)
    assert pad.status()["triggers"]["rt"] == 1.0
    pad.reset()
    assert pad.status()["buttons"] == []
    assert pad.status()["left_stick"] == [0.0, 0.0]


def test_unknown_button_rejected():
    pad = Gamepad(force="dry")
    with pytest.raises(ValueError):
        pad.button("banana")


def test_pad_action_parsing():
    assert Action.from_dict("pad press a").params == {"button": "a", "pressed": True}
    assert Action.from_dict("pad release lb").params == {"button": "lb", "pressed": False}
    assert Action.from_dict("pad dpad left").params == {"direction": "left"}
    stick = Action.from_dict("pad stick right 0.5 -0.5").params
    assert (stick["stick"], stick["x"], stick["y"]) == ("right", 0.5, -0.5)
    assert Action.from_dict("pad trigger rt 0.25").params == {"trigger": "rt", "value": 0.25}
    assert Action.from_dict({"type": "gamepad_button", "button": "x"}).type == "pad_button"
    with pytest.raises(ValueError):
        Action.from_dict({"type": "pad_button"})


def test_executor_drives_pad(tmp_path):
    path = tmp_path / "pad.vcd"
    path.write_text(VCD)
    executor = Executor(DryRunBackend(), gamepad=Gamepad(force="dry"))
    assert "profile" in executor.execute(Action.from_dict(f"pad profile {path}"))
    assert executor.pad.status()["bindings"] == 3
    assert executor.execute(Action.from_dict("pad press b")) == "press b"
    assert executor.execute(Action.from_dict("pad stick left 1 1")).startswith("left stick")
    assert executor.execute(Action.from_dict("pad reset")) == "gamepad reset"
    assert executor.execute(Action.from_dict("pad profile clear")) == "profile cleared"


def test_pad_profile_missing_file_raises():
    from pcauto.core.executor import ActionError

    executor = Executor(DryRunBackend(), gamepad=Gamepad(force="dry"))
    with pytest.raises(ActionError):
        executor.execute(Action.from_dict("pad profile /nope/missing.vcd"))


def test_xinput_button_table_is_complete():
    assert XINPUT_BUTTONS[0x1000] == "a"
    assert XINPUT_BUTTONS[0x8000] == "y"
    assert len(XINPUT_BUTTONS) == 14
