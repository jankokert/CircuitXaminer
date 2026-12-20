"""
window_ex.py - Hauptfenster, Teil „Ex“ (Spuren im Kern): Ex-Interfaces (Grenzklemmen,
editierbar -> Projektdatei) und die Ex-BOM (Rolle ja/docu je Bauteil, anlegen/prüfen/
setzen) samt Overlays. Ergebnisse einer Ex-Analyse (Barrieren, Domänen) zeigt ein
Plugin über `app/plugins.py`.

Mixin für `viewer.MainWindow` — nutzt dessen props_dock (inspector_dock), `view`, `nets`
(net_info.NetInfo), `_manifest()`, `_jump_to_component()` und `_refresh_state()`.
"""
import os

from PySide6.QtWidgets import QMessageBox

import ex_bom
import ex_interfaces
import ioutil
import project_file
import project_yaml
from project_file import BUILD_STAMP, IMPORT_L1   # Ordner im xaminer/


class ExMixin:
    # ---------------------------------------------------------------- Interfaces
    def _is_ex(self):
        """Ex-Projekt? Ohne `intrinsic_safety:` ruhen Ex-BOM-Abfragen, Ex-Rolle im
        Kontextmenü und der Ex-Navigator (project_file.is_ex)."""
        return project_file.is_ex(self._manifest())

    def _interfaces(self):
        return list(((self._manifest().get("intrinsic_safety") or {}).get("interfaces")) or [])

    def _reopen_interface(self, name):
        iface = next((i for i in self._interfaces() if i.get("name") == name), None)
        if iface is None:
            self.props_dock.show_message("Interface nicht gefunden.")
            return
        model = self.nets.model()
        members = iface.get("members") or []
        derived = ex_interfaces.derive(
            model, members, ex_interfaces.reference(iface),
            fallback=self.nets.domain_reference(ex_interfaces.refdes_nets(model), members))
        self.props_dock.show_sheet(ex_interfaces.interface_sheet(
            iface, ex_interfaces.available(model, self._interfaces()), derived,
            ex_interfaces.reference_candidates(model, members),
            highlight=ex_interfaces.highlighted_members(model)), front=True)

    def _on_interfaces_root(self):
        self.props_dock.show_sheet(
            ex_interfaces.interfaces_sheet([i.get("name") for i in self._interfaces()]),
            front=True)

    def _on_interface(self, name):
        self._reopen_interface(name)
        members = next((i.get("members") for i in self._interfaces()
                        if i.get("name") == name), None) or []
        if members:                                   # 1. Mitglied im Schaltplan zeigen (Config bleibt)
            self._jump_to_component(members[0])

    def _save_interfaces(self, ifaces):
        """interfaces in die Projektdatei schreiben (None strippen) + Baum aktualisieren."""
        clean = []
        for it in ifaces:
            d = {"name": it.get("name"), "direction": it.get("direction"),
                 # `reference` MUSS mit in die Whitelist: sonst fiele das deklarierte
                 # Bezugspotenzial beim nächsten Speichern still wieder heraus.
                 "reference": it.get("reference"),
                 "members": it.get("members") or []}
            # Entity-Parameter unter ihren Normnamen; die alten Kurznamen U/I/P/C/L
            # werden dabei einmalig auf Ui/Ii/… gehoben und verschwinden aus der Datei.
            ent = ex_interfaces.entity(it)
            for k in ex_interfaces.ENTITY_KEYS:
                if ent.get(k) is not None:
                    d[k] = ent[k]
            clean.append({k: v for k, v in d.items() if v is not None})
        p = project_file.manifest_path(self.proj_dir)
        project_yaml.set_block(p, ["intrinsic_safety", "interfaces"], clean)
        self._manifest_cache = None
        self._refresh_state()
        self._load_navigators()
        self.view.overlays.refresh()                     # Interface-Rahmen/Kreise nachziehen
        self.view.refresh_tips()

    def _write_interface(self, _subject, field, value):
        """Zeile eines Interfaces geändert (Ablage `ex_interfaces.STORE`)."""
        name, key = field.target.path
        ifaces = self._interfaces()
        iface = next((i for i in ifaces if i.get("name") == name), None)
        if iface is None:
            return
        iface[key] = value
        self._save_interfaces(ifaces)
        self._reopen_interface(value if key == "name" else name)

    def _iface_delete(self, subject, _field, _arg):
        self._save_interfaces([i for i in self._interfaces() if i.get("name") != subject.id])
        self.props_dock.show_message("Interface gelöscht.")

    def _iface_member_add(self, subject, _field, rd):
        self._iface_members(subject.id, lambda m: m if rd in m else m + [rd])

    def _iface_member_remove(self, subject, _field, rd):
        self._iface_members(subject.id, lambda m: [x for x in m if x != rd])

    def _iface_members(self, name, change):
        """Mitglieder eines Interfaces ändern (`change`: Liste -> neue Liste)."""
        ifaces = self._interfaces()
        iface = next((i for i in ifaces if i.get("name") == name), None)
        if iface is None:
            return
        iface["members"] = change(list(iface.get("members") or []))
        self._save_interfaces(ifaces)
        self._reopen_interface(name)

    def _iface_new(self, _subject, _field, _arg):
        ifaces = self._interfaces()
        existing = {i.get("name") for i in ifaces}
        n = 1
        while f"Interface {n}" in existing:
            n += 1
        ifaces.append({"name": f"Interface {n}", "direction": "input", "members": []})
        self._save_interfaces(ifaces)
        self._reopen_interface(f"Interface {n}")

    # -- Ex-BOM: Rolle setzen, anlegen, Overlays ------------------------------
    def _overlay_source(self):
        """Daten der Ex-Overlays: Ex-BOM als {RefDes: Rolle} (None = keine Ex-BOM) und
        die erklärten Interface-Mitglieder (Grenzklemmen), dazu je Interface Name +
        Mitglieder (Titel und Klick der Interface-Rahmen)."""
        bom = ({rd: e["ex"] for rd, e in self._ex_bom.items()}
               if self._ex_bom is not None else None)
        ifaces = [(i.get("name"), list(i.get("members") or [])) for i in self._interfaces()]
        declared = {rd for _n, mem in ifaces for rd in mem}
        return {"bom": bom, "declared": declared, "interfaces": ifaces}

    def _ex_role_of(self, comp):
        """Aktuelle Ex-Rolle eines Bauteils: Grenzklemme -> 'con', sonst Ex-BOM, ohne
        Ex-BOM die Rolle aus dem Import."""
        rd = (comp or {}).get("refdes")
        orig = comp.get("ex_orig", comp.get("ex"))
        declared = {m for i in self._interfaces() for m in (i.get("members") or [])}
        if orig == "con" or rd in declared:
            return "con"
        if self._ex_bom is None:
            return orig if orig in ex_bom.TYPES else None
        return (self._ex_bom.get(rd) or {}).get("ex")

    def _ex_targets(self, comp):
        """Bauteile, auf die eine Ex-Aktion wirkt: die Auswahl, wenn das angeklickte
        dazugehört, sonst nur das angeklickte."""
        sel = self.view.selected_comps()
        rds = {c.get("refdes") for c in sel}
        return sel if (comp or {}).get("refdes") in rds else [comp]

    def _add_ex_menu(self, menu, comp):
        """Untermenü „Ex-Rolle“ -> {QAction: Rolle|None} (Nicht-Ex-Projekt: keins)."""
        if not self._is_ex():
            return {}
        targets = [c for c in self._ex_targets(comp) if c.get("refdes")]
        n = len(targets)
        title = "Ex-Rolle (Ex-BOM)" + (f" — {n} Bauteile" if n > 1 else "")
        sub = menu.addMenu(title)
        roles = {self._ex_role_of(c) for c in targets}
        acts = {}
        for role, text in (("ja", "Ex = ja (eigensicherheitsrelevant)"),
                           ("docu", "Ex = docu (zum Verständnis)"),
                           (None, "nicht Ex")):
            a = sub.addAction(text)
            a.setCheckable(True)
            a.setChecked(roles == {role})
            acts[a] = role
        if roles == {"con"}:                              # Grenzklemmen: gehören den Interfaces
            for a in acts:
                a.setEnabled(False)
            sub.addSeparator()
            sub.addAction("Grenzklemme — Rolle kommt aus den Ex-Interfaces").setEnabled(False)
        elif self._ex_bom is None:
            sub.addSeparator()
            sub.addAction("(legt die Ex-BOM aus dem Schaltplan an)").setEnabled(False)
        return acts

    def _current_sheets(self):
        """Blatt-L1 des letzten Imports (für das Anlegen der Ex-BOM)."""
        stamp = ioutil.read_json(os.path.join(self.proj_dir, BUILD_STAMP), {}) or {}
        out = {}
        for e in stamp.get("sheets") or []:
            l1 = ioutil.read_json(os.path.join(self.proj_dir, IMPORT_L1,
                                               f"{e.get('base')}_L1.json"))
            if l1:
                out[e.get("label") or e.get("base")] = l1
        return out

    def _create_ex_bom(self, ask=True):
        """Ex-BOM einmalig aus dem heutigen Stand des Schaltplans anlegen (Kreis führend,
        Attribut nur noch für docu). Danach ist sie führend. True, wenn es eine Ex-BOM gibt."""
        if self._ex_bom is not None:
            return True
        sheets = self._current_sheets()
        if not sheets:
            QMessageBox.information(self, "Ex-BOM anlegen",
                                    "Es liegt noch kein Import vor — erst das Projekt prüfen lassen.")
            return False
        bom = ex_bom.seed_from_sheets(sheets)
        if ask:
            r = QMessageBox.question(
                self, "Ex-BOM anlegen",
                f"Die Ex-BOM wird aus dem heutigen Stand des Schaltplans angelegt.\n\n"
                f"Danach ist die Ex-BOM führend (Design-Intent). Weichen die Ex-Kreise im "
                f"Schaltplan später von der Ex-BOM ab, meldet der Report das als Hinweis.\n\n"
                f"Datei: {ex_bom.path(self.proj_dir)}\n\nJetzt anlegen?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
            if r != QMessageBox.Yes:
                return False
        ex_bom.save(self.proj_dir, bom)
        self._ex_bom = bom
        self._after_ex_bom_change(f"Ex-BOM angelegt: {len(bom)} Einträge.")
        return True

    def _set_ex_role(self, refs, role):
        """Ex-Rolle (ja/docu/None) für RefDes setzen und die Ex-BOM speichern."""
        if self._ex_bom is None and not self._create_ex_bom(ask=True):
            return
        declared = {m for i in self._interfaces() for m in (i.get("members") or [])}
        done, skipped = [], []
        for rd in refs:
            if not rd:
                continue
            if rd in declared:
                skipped.append(rd)
                continue
            if role is None:
                if self._ex_bom.pop(rd, None) is not None:
                    done.append(rd)
            else:
                e = self._ex_bom.setdefault(rd, {"note": ""})
                e["ex"] = role
                done.append(rd)
        ex_bom.save(self.proj_dir, self._ex_bom)
        msg = (f"Ex-BOM: {', '.join(done[:8])}{' …' if len(done) > 8 else ''} → "
               f"{role or 'nicht Ex'}")
        if skipped:
            msg += f"  ·  übergangen (Grenzklemme): {', '.join(skipped)}"
        self._after_ex_bom_change(msg)

    def check_ex_bom(self):
        """Ex-BOM gegen den aktuellen Import prüfen (Projektstart, nach Aktualisieren).

        Die Ex-BOM ist ein Override über den Schaltplan: fehlende Ex-Attribute im CAD
        sind kein Thema. Fehlt dagegen ein Bauteil der Ex-BOM im Schaltplan VOLLSTÄNDIG
        (entfernt/umbenannt), wird nachgefragt, ob es aus der Ex-BOM soll. Ein „Nein“
        gilt für diese Sitzung; der Befund im Report bleibt.
        Nebenbei: eine Ex-BOM mit veralteten Spalten (Bauteil) wird bereinigt.

        Ohne Ex-BOM: trägt der Schaltplan die Ex-Kennzeichnung (Kreise), wird angeboten,
        die Ex-BOM daraus anzulegen — der Kreis ist der Weg in die Ex-BOM.
        Nicht-Ex-Projekt: keine Abfrage."""
        if not self._is_ex():
            return
        if self._ex_bom is None:
            if not self._exbom_seed_declined and ex_bom.marking_known(self._current_sheets()):
                if not self._create_ex_bom(ask=True):
                    self._exbom_seed_declined = True     # in dieser Sitzung nicht erneut
            return
        changed = []
        if ex_bom.has_legacy_columns(self.proj_dir):
            changed.append("Spalte „Bauteil“ entfernt (steht im Schaltplan)")
        sheets = self._current_sheets()
        gone = [rd for rd in ex_bom.missing_refs(self._ex_bom, sheets)
                if rd not in self._exbom_kept] if sheets else []
        if gone:
            lines = "\n".join(f"  {rd}  (Ex = {self._ex_bom[rd]['ex']})" for rd in gone[:20])
            more = f"\n  … und {len(gone) - 20} weitere" if len(gone) > 20 else ""
            r = QMessageBox.question(
                self, "Ex-BOM prüfen",
                f"Die Ex-BOM nennt {len(gone)} Bauteil(e), die es im Schaltplan nicht "
                f"mehr gibt:\n\n{lines}{more}\n\nEntfernt oder umbenannt? Aus der Ex-BOM "
                f"löschen?\n\n(„Nein“ behält die Einträge; der Report meldet sie weiter.)",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if r == QMessageBox.Yes:
                for rd in gone:
                    self._ex_bom.pop(rd, None)
                changed.append(f"entfernt: {', '.join(gone[:8])}{' …' if len(gone) > 8 else ''}")
            else:
                self._exbom_kept.update(gone)
        if changed:
            ex_bom.save(self.proj_dir, self._ex_bom)
            self._after_ex_bom_change("Ex-BOM: " + "  ·  ".join(changed))

    def _after_ex_bom_change(self, msg=""):
        """Ex-BOM geändert: Overlays, Tooltips, Navigator und Ampel nachziehen. Die
        Ex-Stufen selbst rechnet die Ampel (ein Klick) nach."""
        self.view.overlays.refresh()
        self.view.refresh_tips()
        self._load_navigators()
        self._refresh_state()
        if msg:
            self.statusBar().showMessage(msg)
