"""Tagged-property parsing from synthetic export data."""

import struct

import pytest

from me3_io.package import ME3Package
from me3_io.properties import parse_export_properties
from synth import PccBuilder, Props


@pytest.fixture()
def pkg_and_props():
    b = PccBuilder()
    cls_mic = b.add_import("Engine", "Class", "MaterialInstanceConstant")
    cls_light = b.add_import("Engine", "Class", "PointLightComponent")

    scalar = Props(b).name("ParameterName", "Spec_Pwr").float("ParameterValue", 25.0).end()
    vector = Props(b).name("ParameterName", "Diff_tint").struct(
        "ParameterValue", "LinearColor", struct.pack("<4f", 0.5, 0.25, 0.125, 1.0)
    ).end()
    nested = Props(b).int("A", 7).float("B", 1.5).end()

    mic_props = (
        Props(b)
        .int("Count", -3)
        .int("Count", 9, index=1)  # second element of a static array
        .float("Scale", 2.5)
        .bool("TwoSided", True)
        .object("Parent", -1)
        .name("Group", "Hair")
        .str("Comment", "hello")
        .enum("BlendMode", "EBlendMode", "BLEND_Masked")
        .struct("Location", "Vector", struct.pack("<3f", 1.0, -2.0, 3.5))
        .struct("Custom", "SomeStruct", nested)
        .array("Materials", 3, struct.pack("<3i", 1, -2, 0))
        .array("ScalarParameterValues", 1, scalar)
        .array("VectorParameterValues", 1, vector)
        .array("Empty", 0, b"")
        .end()
    )
    mic = b.add_export(cls_mic, "Mat", data=struct.pack("<i", 0) + mic_props + b"BINARY")

    # FColor is BGRA in memory; StrProperty may be UTF-16 (negative length)
    light_props = Props(b).struct("LightColor", "Color", bytes([10, 20, 30, 255])).str16("Label", "Shépard").end()
    # Components carry a TemplateOwnerClass int before the NetIndex
    light = b.add_export(cls_light, "PointLightComponent0", data=struct.pack("<ii", 0, 0) + light_props)
    pkg = ME3Package("Synth.pcc", raw_bytes=b.build())
    return pkg, pkg.get_export(mic), pkg.get_export(light)


def test_scalar_types(pkg_and_props):
    pkg, mic, _ = pkg_and_props
    props, r = parse_export_properties(pkg, mic)
    assert props["Count"] == -3
    assert [i.value for i in props.get_all("Count")] == [-3, 9]
    assert props["Scale"] == 2.5 and props["TwoSided"] is True
    assert props["Parent"] == -1
    assert str(props["Group"]) == "Hair" and props["Comment"] == "hello"
    assert str(props["BlendMode"]) == "BLEND_Masked"
    assert props["Location"] == (1.0, -2.0, 3.5)
    assert r.read_bytes(6) == b"BINARY", "reader must stop right after the None terminator"


def test_structs_and_arrays(pkg_and_props):
    pkg, mic, _ = pkg_and_props
    props, _ = parse_export_properties(pkg, mic)
    assert props["Custom"]["A"] == 7 and props["Custom"]["B"] == 1.5
    assert props["Materials"] == [1, -2, 0]
    (sp,) = props["ScalarParameterValues"]
    assert str(sp["ParameterName"]) == "Spec_Pwr" and sp["ParameterValue"] == 25.0
    (vp,) = props["VectorParameterValues"]
    assert vp["ParameterValue"] == (0.5, 0.25, 0.125, 1.0)
    assert props["Empty"] == []
    assert "Missing" not in props and props.get("Missing", 42) == 42


def test_component_header_color_and_utf16(pkg_and_props):
    pkg, _, light = pkg_and_props
    props, _ = parse_export_properties(pkg, light)
    assert props["LightColor"] == (30, 20, 10, 255)  # (R, G, B, A) from BGRA
    assert props["Label"] == "Shépard"
