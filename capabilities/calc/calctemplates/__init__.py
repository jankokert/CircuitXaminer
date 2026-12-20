"""
calctemplates - die Rechenvorlagen, je Thema ein Modul.

Jedes Modul registriert seine Vorlagen per `@calcsheet.calc(...)`; `calcsheet.templates()`
lädt alle Module dieses Pakets. Eine Vorlage ist allgemeines Engineering-Wissen — keine
RefDes, keine Netznamen, keine Kundenbegriffe (die bringt die Instanz mit).
"""
