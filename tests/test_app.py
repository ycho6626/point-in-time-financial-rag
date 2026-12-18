from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest


def test_demo_and_interactive_search():
    app = AppTest.from_file("../app.py", default_timeout=60).run()
    assert not app.exception

    def metrics():
        return {m.label: m.value for m in app.metric}

    assert metrics()["Deviation from midpoint"] == "-1.62%"
    assert any("28.922 million below the low end" in line.value for line in app.markdown)
    assert metrics()["Below midpoint"] == "5 / 48"

    def forecast_table():
        return app.dataframe[-2].value.set_index("Alternative forecast")

    upper = forecast_table().loc["Upper end of guidance"]
    assert upper["Alternative MAPE"] == "1.34%" and upper["Alternative closer"] == 38
    assert forecast_table().loc["Growth-adjusted seasonal", "Quarters"] == 12
    app.checkbox[0].check().run()
    assert not app.exception
    growth = forecast_table().loc["Growth-adjusted seasonal"]
    assert growth["Quarters"] == 23 and growth["Midpoint MAPE"] == "1.87%"
    assert growth["Alternative MAPE"] == "2.45%" and growth["Alternative closer"] == 9
    assert forecast_table().loc["Same quarter last year", "Quarters"] == 24
    app.checkbox[0].uncheck().run()
    app.segmented_control[0].set_value("April results").run()
    assert metrics()["Deviation from midpoint"] == "+0.51%"
    app.segmented_control[0].set_value("February update").run()
    assert not app.exception
    assert "Deviation from midpoint" not in metrics()
    app.segmented_control[0].set_value("Before the miss").run()
    assert not app.exception
    assert "Deviation from midpoint" not in metrics()
    app.segmented_control[0].set_value("lululemon results").run()
    assert not app.exception
    assert metrics()["Deviation from midpoint"] == "-1.62%"
    app.multiselect[0].set_value(["LULU"]).run()
    assert not app.exception
    assert metrics()["Below midpoint"] == "2 / 8"
    assert forecast_table().loc["Upper end of guidance", "Quarters"] == 8
    app.button[0].click().run()
    assert not app.exception
    first = app.tabs[1].text[0].value
    if Path("data/raw/0001045810-25-000207.html").exists():
        assert "not assumed any H20 shipments to China" in first
    else:
        assert "FY2026Q3" in first
        assert "$54.0 billion, plus or minus 2%" in first
    assert app.dataframe[-1].value["Correct numbers"].tolist() == [177, 162]

    app.segmented_control[0].set_value("Custom").run()
    app.date_input[0].set_value(None).run()
    assert not app.exception and any("availability date" in notice.value for notice in app.info)
    assert "Deviation from midpoint" not in metrics()
    app.date_input[0].set_value(date(2025, 4, 18)).run()
    assert not app.exception and "Deviation from midpoint" in metrics()
    app.date_input[1].set_value(None).run()
    assert not app.exception and app.button[0].disabled
    app.date_input[1].set_value(date(2025, 9, 1)).run()
    assert not app.exception and not app.button[0].disabled
