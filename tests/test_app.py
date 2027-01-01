"""Open each screen and save a decision through the app."""

import pytest
from streamlit.testing.v1 import AppTest

import database
from generate_data import PROJECT_ROOT


@pytest.fixture
def app(tmp_path, monkeypatch):
    test_path = tmp_path / "test.db"
    original_connect = database.connect
    monkeypatch.setattr(
        database, "connect", lambda: original_connect(test_path)
    )
    return AppTest.from_file(
        str(PROJECT_ROOT / "app.py"), default_timeout=60
    ).run()


@pytest.mark.parametrize(
    "page_name",
    [
        "Records",
        "Rules",
        "Review queue",
        "Corrective actions",
        "Repeat problems",
        "Dashboard",
    ],
)
def test_each_screen_opens_with_the_data_label(app, page_name):
    app.sidebar.radio[0].set_value(page_name).run()
    assert not app.exception
    assert app.header[0].value == page_name
    assert "Synthetic demonstration data" in app.info[0].value


def test_reviewer_can_confirm_and_reset(app):
    app.sidebar.radio[0].set_value("Review queue").run()
    unreviewed_count = int(app.metric[0].value)
    app.text_input[0].set_value("Reviewer 1")
    app.main.radio[0].set_value(database.CONFIRMED)
    app.text_area[0].set_value("No session time in the record")
    app.button[0].click().run()
    assert not app.exception
    assert int(app.metric[0].value) == unreviewed_count - 1
    assert app.metric[1].value == "1"

    app.sidebar.checkbox[0].check().run()
    app.sidebar.button[0].click().run()
    assert int(app.metric[0].value) == unreviewed_count
    assert app.metric[1].value == "0"


def test_confirmed_deficiency_can_be_fixed_and_closed(app):
    app.sidebar.radio[0].set_value("Review queue").run()
    app.text_input[0].set_value("Reviewer 1")
    app.main.radio[0].set_value(database.CONFIRMED)
    app.text_area[0].set_value("No session time in the record")
    app.button[0].click().run()

    app.sidebar.radio[0].set_value("Corrective actions").run()
    app.text_input[0].set_value("Owner 1")
    app.text_area[0].set_value("Add the session times")
    app.button[0].click().run()
    assert [metric.value for metric in app.metric] == ["1", "0", "0"]

    app.text_area[0].set_value("Late entry added with session times")
    app.button[0].click().run()
    assert [metric.value for metric in app.metric] == ["0", "1", "0"]

    app.text_input[0].set_value("owner 1")
    app.main.radio[0].set_value("Close the case")
    app.text_area[0].set_value("Times are now documented")
    app.button[0].click().run()
    assert "other than the owner" in app.error[0].value

    app.text_input[0].set_value("Reviewer 2")
    app.button[0].click().run()
    assert not app.exception
    assert [metric.value for metric in app.metric] == ["0", "0", "1"]


def test_dashboard_changes_when_example_reviews_are_loaded(app):
    app.sidebar.radio[0].set_value("Dashboard").run()
    values_before = {metric.label: metric.value for metric in app.metric}
    assert values_before["Confirmed"] == "0"
    assert values_before["False alert rate"] == "No data"

    app.sidebar.button[1].click().run()
    assert not app.exception
    values_after = {metric.label: metric.value for metric in app.metric}
    assert values_after["Possible gaps"] == values_before["Possible gaps"]
    assert int(values_after["Confirmed"]) > 0
    assert values_after["False alert rate"] != "No data"
