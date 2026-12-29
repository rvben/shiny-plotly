"""The numeric view encoder only handles the values shared by the two JSON engines."""

import json
import sys
from unittest.mock import Mock, patch

import numpy as np
import pytest
from plotly.io.json import config, to_json_plotly

from shiny_plotly import _resample as sampler


def traces(y, **attributes):
    _, record = sampler.resample_figure({"data": [{"y": y, **attributes}]}, 12)
    result = sampler.view_update(record, {"axes": {"x": (0, 100)}})
    assert result is not None
    return result


@pytest.fixture
def codec(monkeypatch):
    codec = Mock(OPT_SERIALIZE_NUMPY=16)
    monkeypatch.setitem(sys.modules, "meteorjson", codec)
    monkeypatch.setattr(sampler, "get_module", lambda name: None)
    monkeypatch.setattr(config, "default_engine", "auto")
    return codec


def test_numeric_views_use_shinys_loaded_encoder_and_recover_if_it_declines(codec):
    data = traces(np.arange(32, dtype=np.float64), x=np.arange(32, dtype=np.int64))
    args = [4, 2, data]
    expected = to_json_plotly(args)
    assert isinstance(expected, str)
    codec.dumps.return_value = expected.encode()
    with patch.object(sampler, "to_json_plotly", side_effect=AssertionError):
        assert sampler._encode_view(4, 2, data) == expected
    codec.dumps.assert_called_once_with(args, option=codec.OPT_SERIALIZE_NUMPY)
    codec.dumps.side_effect = TypeError
    assert sampler._encode_view(4, 2, data) == expected


def test_view_encoding_respects_plotly_settings_and_unavailable_codecs(codec, monkeypatch):
    data = traces(np.arange(32))
    monkeypatch.setattr(config, "default_engine", "json")
    assert sampler._encode_view(1, 2, data) == to_json_plotly([1, 2, data])
    monkeypatch.setattr(config, "default_engine", "auto")
    monkeypatch.setattr(sampler, "get_module", lambda name: object())
    assert sampler._encode_view(1, 2, data) == to_json_plotly([1, 2, data])
    monkeypatch.delitem(sys.modules, "meteorjson")
    assert sampler._encode_view(1, 2, data) == to_json_plotly([1, 2, data])
    codec.dumps.assert_not_called()


def test_numeric_json_round_trip_preserves_extrema_nonfinite_values_and_indices(monkeypatch):
    # Test the NumPy codec on both generations of Shiny.
    codec = sampler.get_module("meteorjson") or pytest.importorskip("orjson")
    monkeypatch.setitem(sys.modules, "meteorjson", codec)
    monkeypatch.setattr(sampler, "get_module", lambda name: None)
    monkeypatch.setattr(config, "default_engine", "auto")
    y = np.resize([np.nan, 0.1, -0.0, np.inf, -np.inf, 1e-20, 1e150], 35)
    data = traces(y, x=np.arange(len(y), dtype=np.int64))
    expected = to_json_plotly([7, 9, data], engine="json")
    assert isinstance(expected, str)
    with patch.object(sampler, "to_json_plotly", side_effect=AssertionError):
        assert json.loads(sampler._encode_view(7, 9, data)) == json.loads(expected)


def test_non_numeric_metadata_and_narrow_floats_stay_with_plotly(codec):
    y = np.arange(32)
    for result, seq in (
        (traces(y), "</script>"),
        (traces(y, customdata=["</script>"] * len(y)), 1),
        (traces(y, selectedpoints=[1, 2]), 1),
        (traces(y, x=np.arange(32).astype("datetime64[D]")), 1),
        (traces(np.full(32, 0.123456789, dtype=np.float32)), 1),
    ):
        expected = to_json_plotly([1, seq, result])
        assert sampler._encode_view(1, seq, result) == expected
    codec.dumps.assert_not_called()
