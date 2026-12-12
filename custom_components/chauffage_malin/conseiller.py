"""Propositions d'économies côté Home Assistant (v0.1.8).

- relit les 7 derniers jours dans l'historique (recorder) ;
- calcule les propositions (advisor.py) ;
- les envoie par notification, avec les boutons « Appliquer » et « Refuser » ;
- n'applique une proposition QUE sur décision de Fred (bouton ou service).

Seule action possible : régler une consigne de preset (entité number de
Versatile Thermostat). Aucun planning, aucune chaudière, aucun Shelly n'est
touché.
"""

from __future__ import annotations

from datetime import timedelta
import logging
import zlib
from typing import TYPE_CHECKING, Any

from homeassistant.const import STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from .advisor import Memoire, PieceEntree, Proposition, propose
from .analysis import BilanPiece, EtatPiece, analyse
from .const import (
    ACTION_NO,
    ACTION_OK,
    MAX_NOTIFIED,
    PROPOSALS_DAYS,
    SIGNAL_UPDATED,
)

if TYPE_CHECKING:
    from .manager import ChauffageMalinManager

_LOGGER = logging.getLogger(__name__)


def _float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class Conseiller:
    """Calcule, envoie et applique (sur accord) les propositions."""

    def __init__(self, manager: ChauffageMalinManager, data: dict[str, Any] | None) -> None:
        self.m = manager
        self.hass: HomeAssistant = manager.hass
        data = data or {}
        self.memoire = Memoire.load(data.get("memoire"))
        self.souhaite: dict[str, float] = dict(data.get("confort_souhaite") or {})
        self.propositions: list[Proposition] = []
        self.bilan: dict[str, BilanPiece] = {}
        self.analyse_at: float | None = None
        self.erreur: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"memoire": self.memoire.to_dict(), "confort_souhaite": self.souhaite}

    # -- consignes de Versatile -------------------------------------------------
    def _entite_preset(self, cid: str, preset: str) -> tuple[str | None, bool]:
        """(entité number de la consigne, commune à plusieurs pièces ?)."""
        obj = cid.split(".", 1)[1]
        propre = f"number.{obj}_preset_{preset}_temp"
        st = self.hass.states.get(propre)
        if st is not None and st.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            # Versatile garde parfois les entités propres à 7 °C quand la pièce
            # suit la configuration centrale : on vérifie que la valeur sert.
            clim = self.hass.states.get(cid)
            temps = (clim.attributes.get("preset_temperatures") or {}) if clim else {}
            utilisee = _float(temps.get(f"{preset}_temp"))
            if utilisee is None or abs(utilisee - (_float(st.state) or 0)) < 0.05:
                return propre, False
        centrale = f"number.central_configuration_preset_{preset}_temp"
        if self.hass.states.get(centrale) is not None:
            return centrale, True
        return None, False

    def _valeur(self, entite: str | None) -> float | None:
        if not entite:
            return None
        st = self.hass.states.get(entite)
        return _float(st.state) if st is not None else None

    # -- historique ---------------------------------------------------------------
    async def _historique(self, debut, fin) -> dict[str, list[Any]]:
        from homeassistant.components.recorder import get_instance, history  # noqa: PLC0415

        ids = [*self.m.rooms.keys()]
        if self.m.burner:
            ids.append(self.m.burner)
        return await get_instance(self.hass).async_add_executor_job(
            lambda: history.get_significant_states(
                self.hass,
                debut,
                fin,
                ids,
                None,
                True,  # état au début de la fenêtre
                False,  # tous les changements (attributs compris)
                False,
                False,
            )
        )

    async def async_rafraichir(self) -> None:
        """Relit 7 jours d'historique et recalcule les propositions."""
        fin = dt_util.utcnow()
        debut = fin - timedelta(days=PROPOSALS_DAYS)
        try:
            hist = await self._historique(debut, fin)
        except Exception as err:  # noqa: BLE001 - recorder absent, base occupée…
            self.erreur = f"Historique illisible : {err}"
            _LOGGER.warning("Chauffage Malin : %s", self.erreur)
            hist = {}
        else:
            self.erreur = None

        bruleur: list[tuple[float, bool]] = []
        for st in hist.get(self.m.burner or "", []):
            if st.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                continue
            bruleur.append((st.last_changed.timestamp(), st.state == STATE_ON))
        pieces: dict[str, list[EtatPiece]] = {}
        for cid in self.m.rooms:
            etats = []
            for st in hist.get(cid, []):
                if st.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                    continue
                a = st.attributes
                vanne = _float(a.get("valve_open_percent"))
                if vanne is None:
                    on = _float(a.get("on_percent"))
                    vanne = on * 100 if on is not None else None
                if st.state == "off":
                    vanne = 0.0
                etats.append(EtatPiece(st.last_updated.timestamp(), vanne, a.get("preset_mode")))
            pieces[cid] = etats

        avance: dict[str, float] = {}
        for cid, learner in self.m.rooms.items():
            pre = learner.preheat_minutes(2.0, None)
            avance[cid] = min(120.0, max(30.0, pre)) if pre else 60.0

        self.bilan = await self.hass.async_add_executor_job(
            analyse,
            debut.timestamp(),
            fin.timestamp(),
            bruleur,
            pieces,
            self.m.usage,
            avance,
            lambda t: dt_util.as_local(dt_util.utc_from_timestamp(t)),
        )
        self.propositions = propose(
            self._entrees(), self.m.litres_per_hour, self.memoire, fin.timestamp()
        )
        self.analyse_at = fin.timestamp()
        self.m.save_soon()
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)

    def _entrees(self) -> list[PieceEntree]:
        out = []
        for cid, learner in self.m.rooms.items():
            st = self.hass.states.get(cid)
            nom = (st.attributes.get("friendly_name") if st else None) or cid
            c_ent, c_commun = self._entite_preset(cid, "comfort")
            e_ent, e_commun = self._entite_preset(cid, "eco")
            confort, eco = self._valeur(c_ent), self._valeur(e_ent)
            if confort is not None and cid not in self.souhaite:
                self.souhaite[cid] = confort
            b = self.bilan.get(cid, BilanPiece())
            spec = self.m.specs.get(cid)
            s = learner.stats
            out.append(
                PieceEntree(
                    cid=cid,
                    nom=nom,
                    confort=confort,
                    eco=eco,
                    confort_entite=c_ent,
                    eco_entite=e_ent,
                    commun=c_commun or e_commun,
                    confort_souhaite=self.souhaite.get(cid),
                    depassement=s.overshoot_over_target,
                    depassement_mesures=s.overshoot_samples,
                    delai_pic_min=s.time_to_peak_min,
                    pertes_w_k=spec.pertes_w_k(False) if spec else None,
                    confort_h_7j=b.confort_h,
                    inutile_h_7j=b.inutile_h,
                    jours_suivis=len(b.jours),
                    habitudes=bool(self.m.usage.get(cid)),
                    solo_7j=b.solo,
                    solo_s_7j=b.solo_s,
                )
            )
        return out

    # -- notifications ----------------------------------------------------------
    async def async_envoyer(self, seulement_nouvelles: bool) -> int:
        now = dt_util.utcnow().timestamp()
        a_envoyer = [
            p for p in self.propositions
            if not (seulement_nouvelles and p.id in self.memoire.notifiees)
        ][:MAX_NOTIFIED]
        for p in a_envoyer:
            await self._notifier(p)
            self.memoire.notifiees[p.id] = now
        self.m.save_soon()
        return len(a_envoyer)

    def _message(self, p: Proposition) -> str:
        txt = f"{p.texte}\nGain estimé ≈ {str(p.gain_l_semaine).replace('.', ',')} L de fioul par semaine (confiance {p.confiance})."
        if p.avertissement:
            txt += f"\n⚠️ {p.avertissement}"
        if not p.applicable:
            txt += "\nÀ faire dans le planning (Chauffage Malin ne modifie pas les plannings)."
        return txt

    @staticmethod
    def _code(pid: str) -> str:
        return f"{zlib.crc32(pid.encode()):08x}"

    def _telegram_chat(self) -> int | str | None:
        service = (self.m.notify_service or "").strip()
        if not service.lower().startswith("telegram:"):
            return None
        chat = service.split(":", 1)[1].strip()
        try:
            return int(chat)
        except ValueError:
            return chat

    async def _notifier(self, p: Proposition) -> None:
        service = (self.m.notify_service or "").strip()
        titre = f"Chauffage Malin · {p.titre}"
        chat = self._telegram_chat()
        if chat is not None:
            ok = "✅ Appliquer" if p.applicable else "✅ C'est fait"
            code = self._code(p.id)
            try:
                await self.hass.services.async_call(
                    "telegram_bot",
                    "send_message",
                    {
                        "chat_id": chat,
                        "title": f"🔥 {titre}",
                        "message": self._message(p),
                        "inline_keyboard": [f"{ok}:/cm_ok_{code}, ❌ Refuser:/cm_no_{code}"],
                    },
                    blocking=True,
                )
                return
            except Exception as err:  # noqa: BLE001
                self.erreur = f"Telegram impossible : {err}"
                _LOGGER.warning("Chauffage Malin : %s", self.erreur)
            service = ""
        if service.startswith("notify."):
            service = service.split(".", 1)[1]
        if service:
            ok = "Appliquer" if p.applicable else "C'est fait"
            try:
                await self.hass.services.async_call(
                    "notify",
                    service,
                    {
                        "title": titre,
                        "message": self._message(p),
                        "data": {
                            "tag": f"chauffage_malin_{zlib.crc32(p.id.encode())}",
                            "channel": "Chauffage Malin",
                            "importance": "high",
                            "actions": [
                                {"action": f"{ACTION_OK}{p.id}", "title": ok},
                                {"action": f"{ACTION_NO}{p.id}", "title": "Refuser"},
                            ],
                        },
                    },
                    blocking=True,
                )
                return
            except Exception as err:  # noqa: BLE001
                self.erreur = f"Notification impossible ({service}) : {err}"
                _LOGGER.warning("Chauffage Malin : %s", self.erreur)
        await self.hass.services.async_call(
            "persistent_notification",
            "create",
            {
                "title": titre,
                "message": self._message(p)
                + f"\n\nPour appliquer : service chauffage_malin.appliquer_proposition, id « {p.id} ».",
                "notification_id": f"chauffage_malin_{zlib.crc32(p.id.encode())}",
            },
            blocking=True,
        )

    @callback
    def action_mobile(self, event: Event) -> None:
        action = str(event.data.get("action") or "")
        if action.startswith(ACTION_OK):
            self.hass.async_create_task(self.async_appliquer(action[len(ACTION_OK):]))
        elif action.startswith(ACTION_NO):
            self.hass.async_create_task(self.async_refuser(action[len(ACTION_NO):]))

    @callback
    def action_telegram(self, event: Event) -> None:
        data = str(event.data.get("data") or "")
        if not data.startswith(("/cm_ok_", "/cm_no_")):
            return
        code = data[7:]
        prop = next((p for p in self.propositions if self._code(p.id) == code), None)
        pid = prop.id if prop else ""

        async def _run() -> None:
            if data.startswith("/cm_ok_"):
                msg = await self.async_appliquer(pid, confirmer=False)
            else:
                msg = await self.async_refuser(pid)
            try:
                await self.hass.services.async_call(
                    "telegram_bot",
                    "answer_callback_query",
                    {"callback_query_id": event.data.get("id"), "message": msg[:190]},
                    blocking=True,
                )
                msg_info = event.data.get("message") or {}
                if msg_info.get("message_id") and event.data.get("chat_id"):
                    await self.hass.services.async_call(
                        "telegram_bot",
                        "edit_replymarkup",
                        {
                            "chat_id": event.data.get("chat_id"),
                            "message_id": msg_info.get("message_id"),
                            "inline_keyboard": [],
                        },
                        blocking=True,
                    )
                    await self.hass.services.async_call(
                        "telegram_bot",
                        "send_message",
                        {"chat_id": event.data.get("chat_id"), "message": msg},
                        blocking=True,
                    )
            except Exception:  # noqa: BLE001
                _LOGGER.debug("Réponse Telegram non envoyée", exc_info=True)

        self.hass.async_create_task(_run())

    # -- décisions de Fred ---------------------------------------------------------
    def _trouve(self, pid: str) -> Proposition | None:
        return next((p for p in self.propositions if p.id == pid), None)

    async def async_appliquer(self, pid: str, confirmer: bool = True) -> str:
        p = self._trouve(pid)
        if p is None:
            return "Proposition introuvable (déjà traitée ou plus d'actualité)."
        now = dt_util.utcnow().timestamp()
        if p.applicable:
            await self.hass.services.async_call(
                "number", "set_value", {"entity_id": p.entite, "value": p.valeur}, blocking=True
            )
            decision, retour = "appliquee", f"Appliqué : {p.titre}."
        else:
            decision, retour = "faite", f"Noté comme fait : {p.titre}."
        self.memoire.note(now, p, decision)
        self.propositions = [x for x in self.propositions if x.id != pid]
        if confirmer:
            await self._confirmer(retour)
        self.m.save_soon()
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)
        return retour

    async def async_refuser(self, pid: str) -> str:
        p = self._trouve(pid)
        if p is None:
            return "Proposition introuvable."
        self.memoire.note(dt_util.utcnow().timestamp(), p, "refusee")
        self.propositions = [x for x in self.propositions if x.id != pid]
        self.m.save_soon()
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)
        return f"Refusé : {p.titre} (pas reproposé avant 14 jours)."

    async def _confirmer(self, texte: str) -> None:
        service = (self.m.notify_service or "").strip()
        chat = self._telegram_chat()
        if chat is not None:
            try:
                await self.hass.services.async_call(
                    "telegram_bot", "send_message", {"chat_id": chat, "message": texte}, blocking=True
                )
            except Exception:  # noqa: BLE001
                _LOGGER.debug("Confirmation Telegram non envoyée", exc_info=True)
            return
        if service.startswith("notify."):
            service = service.split(".", 1)[1]
        if not service:
            return
        try:
            await self.hass.services.async_call(
                "notify", service, {"title": "Chauffage Malin", "message": texte}, blocking=True
            )
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Confirmation non envoyée", exc_info=True)

    # -- exposé dans le capteur -------------------------------------------------------
    def attributs(self) -> dict[str, Any]:
        return {
            "gain_total_l_semaine": round(sum(p.gain_l_semaine for p in self.propositions), 2),
            "propositions": [p.to_dict() for p in self.propositions],
            "bilan_7_jours": {
                cid: {
                    "confort_h": b.confort_h,
                    "confort_piece_vide_h": b.inutile_h,
                    "relances_seule": b.solo,
                    "brûleur_relances_seule_min": round(b.solo_s / 60),
                }
                for cid, b in self.bilan.items()
            },
            "confort_souhaite": self.souhaite,
            "decisions": list(reversed(self.memoire.journal[-10:])),
            "notification": self.m.notify_service or "notification persistante",
            "derniere_analyse": dt_util.as_local(dt_util.utc_from_timestamp(self.analyse_at)).isoformat()
            if self.analyse_at
            else None,
            "erreur": self.erreur,
            "note": "Propositions seulement : rien n'est appliqué sans l'accord de Fred "
            "(bouton de la notification ou service chauffage_malin.appliquer_proposition). "
            "Gains : estimations prudentes, calées sur la consommation mesurée de la maison.",
        }
