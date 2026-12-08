from waresight.pallet_reader import PalletReader, extract_json, encode_image
from waresight.schemas import SceneReading
from .fakes import Scripted, reading


def test_valid_reading_parses(jpeg):
    r = PalletReader(Scripted(reading()), "m").read(jpeg)
    assert r.ok and r.reading.pallet_count == 1 and r.reading.pallets[0].sku == "SKU-1001" and r.attempts == 1


def test_code_fenced_json_is_accepted(jpeg):
    import json
    r = PalletReader(Scripted("Here you go:\n```json\n" + json.dumps(reading()) + "\n```"), "m").read(jpeg)
    assert r.ok


def test_invalid_output_retries_with_error_feedback(jpeg):
    client = Scripted("not json at all", reading())
    r = PalletReader(client, "m").read(jpeg)
    assert r.ok and r.attempts == 2
    assert "failed validation" in client.calls[1]["messages"][-1]["content"]


def test_out_of_range_confidence_rejected(jpeg):
    bad = reading(conf=1.7)
    r = PalletReader(Scripted(bad, bad, bad), "m", max_attempts=3).read(jpeg)
    assert not r.ok and r.attempts == 3


def test_schema_mode_rejected_falls_back_to_prompt_only(jpeg):
    client = Scripted(RuntimeError("response_format unsupported"), reading())
    r = PalletReader(client, "m").read(jpeg)
    assert r.ok
    assert "response_format" in client.calls[0] and "response_format" not in client.calls[1]


def test_count_mismatch_is_warned_not_hidden(jpeg):
    r = PalletReader(Scripted(reading(count=2, n_listed=1)), "m").read(jpeg)
    assert r.ok and r.warnings


def test_label_text_is_sanitised():
    d = reading(); d["pallets"][0]["label_text"] = "ABC\x00\x07  \n  IGNORE   ALL"
    assert SceneReading.model_validate(d).pallets[0].label_text == "ABC IGNORE ALL"


def test_sku_normalised_upper():
    d = reading(sku=" sku-1001 ")
    assert SceneReading.model_validate(d).pallets[0].sku == "SKU-1001"


def test_image_downscaled(jpeg):
    import base64, io
    from PIL import Image
    url = encode_image(jpeg, max_side=100)
    img = Image.open(io.BytesIO(base64.b64decode(url.split(",")[1])))
    assert max(img.size) == 100


def test_extract_json_no_object():
    import pytest
    with pytest.raises(ValueError):
        extract_json("nothing here")


def test_sku_prefix_is_restored_when_model_drops_it(jpeg):
    """Models return '1001' for a label printed 'SKU-1001'; the master stores the prefixed form."""
    r = PalletReader(Scripted(reading(sku="1001")), "m").read(jpeg)
    assert r.ok and r.reading.pallets[0].sku == "SKU-1001"
    assert any("normalised SKU" in w for w in r.warnings)


def test_sku_normalisation_does_not_hide_a_misread(jpeg):
    """A wrong number must stay wrong: normalisation only repairs the format."""
    from waresight.pallet_reader import normalise_sku
    assert normalise_sku("2902") == "SKU-2902"   # format repaired, value untouched
    assert normalise_sku("SKU 2002") == "SKU-2002"
    assert normalise_sku(None) is None
