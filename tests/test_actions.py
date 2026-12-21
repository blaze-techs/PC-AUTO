import pytest

from pcauto.core.actions import Action, parse_actions, parse_line, split_keys


def test_parse_text_dsl():
    action = parse_line("click 120 480")
    assert action.type == "click"
    assert action.point == (120, 480)

    double = parse_line("doubleclick 300 200")
    assert double.params["clicks"] == 2

    right = parse_line("rightclick 40 40")
    assert right.params["button"] == "right"


def test_parse_quoted_text_keeps_spaces():
    action = parse_line('type "hello  world"')
    assert action.params["text"] == "hello  world"


def test_parse_multi_action_payload():
    actions = parse_actions("click 10 20\ntype hi\nkey ctrl+s")
    assert [a.type for a in actions] == ["click", "type", "key"]


def test_model_aliases():
    assert Action.from_dict({"action": "left_click", "x": 5, "y": 6}).type == "click"
    assert Action.from_dict({"type": "delay", "seconds": 2}).type == "wait"
    assert Action.from_dict({"type": "key_combo", "keys": "ctrl+v"}).type == "key"


def test_numeric_coercion():
    action = Action.from_dict({"type": "click", "x": "10.7", "y": "20"})
    assert action.params["x"] == 10 and action.params["y"] == 20


def test_invalid_actions_raise():
    with pytest.raises(ValueError):
        Action.from_dict({"type": "teleport"})
    with pytest.raises(ValueError):
        Action.from_dict({"type": "drag", "x": 1, "y": 2})
    with pytest.raises(ValueError):
        Action.from_dict({"type": "type", "text": "  "})
    with pytest.raises(ValueError):
        Action.from_dict({"type": "key", "keys": ""})


def test_split_keys():
    assert split_keys("ctrl+shift+s") == ["ctrl", "shift", "s"]
    assert split_keys("Alt-F4") == ["alt", "f4"]


def test_describe_is_human_readable():
    assert "click left at (10, 20)" in Action.make("click", x=10, y=20).describe()


def test_unknown_params_are_dropped():
    action = Action.from_dict({"type": "click", "x": 1, "y": 2, "bogus": True})
    assert "bogus" not in action.to_dict()
