"""Pin-Nummern je Instanz (build_l1_edif.instance_pinnum): einpolige Gatter eines Steckers."""
import edif
import build_l1_edif

# Pulsonix-Stecker als einpolige Gatter: die Zelle nennt für ihren einen Port alle Nummern.
CELL = {"pinnum": {"1": "1 2 3 4"}, "pinname": {"1": "1"}}


def _inst(pin_display):
    return edif.parse(f"""
(instance (rename I1 "I1")
  (viewRef NORMAL (cellRef X4 (libraryRef PULSONIX)))
  (designator (stringDisplay "X1C"))
  (portInstance (name &1)
    (designator (stringDisplay "{pin_display}"))))""")


def test_gatter_nummer_von_der_instanz():
    assert build_l1_edif.instance_pinnum(_inst("3"), CELL) == {"1": "3"}


def test_ohne_portinstance_bleibt_die_zelle():
    inst = edif.parse('(instance (rename I2 "I2") (designator (stringDisplay "R1")))')
    assert build_l1_edif.instance_pinnum(inst, CELL) == {"1": "1 2 3 4"}
