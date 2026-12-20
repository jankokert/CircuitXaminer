"""Gemeinsames Datumsfeld (app/date_field.py): gespeichert ISO, angezeigt TT.MM.JJJJ."""
import date_field as df


def test_anzeige():
    assert df.to_display("2027-03-01") == "01.03.2027"
    assert df.to_display("") == ""
    assert df.to_display(None) == ""
    assert df.to_display("bald") == "bald"            # Unlesbares bleibt sichtbar
