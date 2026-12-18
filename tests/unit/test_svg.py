import xml.etree.ElementTree as ET

from services.dashboard import svg


def parse(text):
    return ET.fromstring(text)


def test_histogram_draws_bars_and_reference():
    root = parse(svg.histogram([1, 2, None, 4], [1.5, 1.5, 1.5, 1.5], title="mll <&>", x_labels=("70", "110")))
    ns = "{http://www.w3.org/2000/svg}"
    assert len(root.findall(f"{ns}rect")) == 4
    assert len(root.findall(f"{ns}polyline")) == 1
    assert "mll <&>" in "".join(root.itertext())


def test_histogram_without_reference_or_values():
    parse(svg.histogram([0, 0, 0]))
    parse(svg.histogram([]))


def test_heatmap_cells_and_tooltips():
    root = parse(svg.heatmap(list(range(6)), (2, 3), title="occ"))
    rects = root.findall("{http://www.w3.org/2000/svg}rect")
    assert len(rects) == 6
    assert "eta bin 1, phi bin 2: 5" in "".join(root.itertext())


def test_ratio_colours_mark_deficit_and_excess():
    assert svg._ratio_colour(0.0) == "rgb(255,55,55)"
    assert svg._ratio_colour(1.0) == "rgb(255,255,255)"
    assert svg._ratio_colour(2.0).endswith(",255)")


def test_line_chart_with_several_series():
    root = parse(svg.line_chart({"a": [1, 2, 3], "b": [], "c": [0.5]}, title="t", y_label="blocks"))
    assert len(root.findall("{http://www.w3.org/2000/svg}polyline")) == 2
