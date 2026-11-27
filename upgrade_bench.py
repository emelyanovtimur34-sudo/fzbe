# -*- coding: utf-8 -*-
"""
Верстак модернизации оружия — ядро (tag-based).

Что изменилось по сравнению со старой (gunid-based) версией:

1. Проверка применимости апгрейда больше НЕ зависит от конкретного gunid
   результата. Апгрейд описывается относительно БАЗОВОГО оружия и набора
   ТЕГОВ, которые он добавляет:
     - base          : базовый gunid оружия (fzbe:akm)
     - add_tags      : теги, которые апгрейд вносит (dovetail, receiver_rail...)
     - requires_tags : теги, которые должны уже присутствовать
     - conflict_tags : теги, с которыми апгрейд несовместим
   Поэтому для одного базового оружия достаточно ОДНОГО списка апгрейдов —
   больше не нужно плодить варианты под каждый gunid ("размноженные"
   fzbe:akm_dovetail, fzbe:akm_dovetail_v2, ...).

2. Итоговый gunid (result_gunid) по-прежнему задаётся у каждого апгрейда —
   детали (build-in attachments) добавляются только через разные gunid, эта
   логика сохранена. Но выбор того, КАКОЙ gunid даст нужный набор тегов,
   делает сам конфиг, а код работает с тегами.

3. Защита от повторной установки: состояние оружия — это МНОЖЕСТВО тегов.
   Если на оружии уже висит тег `dovetail` (планка поставлена), апгрейд с
   `add_tags: ["dovetail"]` автоматически считается уже применённым и
   повторно не предлагается — даже если текущий gunid ещё не равен целевому.
   Пример из задачи: база fzbe:akm -> fzbe:akm_dovetail (тег dovetail).
   Следующий апгрейд до fzbe:akm_dovetail_receiver опирается на ту же базу
   + уже применённый тег боковой планки, поэтому при повторном проходе
   планка случайно не установится ещё раз.

4. Умная система превью (см. PreviewResolver):
   - preview базы прописывается отдельно (weapons[base].preview);
   - для каждого тега можно задать свои превью; ключ превью — это
     комбинация тегов через "|", например "dovetail|receiver_rail";
   - резолвер подбирает картинку для текущего набора тегов по принципу
     наибольшего совпадения (самая специфичная комбинация), при отсутствии
     точного совпадения — первое подходящее превью любого из тегов,
     иначе — превью базы.

Публичный API:
    UpgradeBench(config_path_or_dict)
        .state_from_gunid(gunid)            -> WeaponState | None
        .available_upgrades(state)          -> [Upgrade]  (применимые сейчас)
        .applied_upgrades(state)            -> [Upgrade]  (уже «покрыты» тегами)
        .unavailable_upgrades(state)        -> [(Upgrade, причина)]
        .apply(state, upgrade_id)           -> новый WeaponState
        .preview_for(state)                 -> путь к png
        .preview_for_upgrade(upgrade)       -> путь к png (как будет после установки)
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional, Union


# ---------------------------------------------------------------------------
# Модель данных
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Upgrade:
    """Апгрейд, привязанный к БАЗЕ и ТЕГАМ, а не к каждому gunid варианта."""

    id: str
    base: str                          # базовый gunid, к которому относится апгрейд
    result_gunid: str                  # итоговый gunid (замена gunid сохранена)
    add_tags: frozenset = field(default_factory=frozenset)
    requires_tags: frozenset = field(default_factory=frozenset)
    conflict_tags: frozenset = field(default_factory=frozenset)
    cost_rub: float = 0
    description: str = ""
    preview: Optional[str] = None      # явный путь превью для этого апгрейда (опционально)

    @classmethod
    def from_dict(cls, d: dict) -> "Upgrade":
        if "base" not in d:
            raise ValueError(f"Upgrade '{d.get('id', '?')}': поле 'base' обязательно")
        if "result_gunid" not in d:
            raise ValueError(f"Upgrade '{d.get('id', '?')}': поле 'result_gunid' обязательно")
        return cls(
            id=d["id"],
            base=d["base"],
            result_gunid=d["result_gunid"],
            add_tags=frozenset(d.get("add_tags", [])),
            requires_tags=frozenset(d.get("requires_tags", [])),
            conflict_tags=frozenset(d.get("conflict_tags", [])),
            cost_rub=d.get("cost_rub", 0),
            description=d.get("description", ""),
            preview=d.get("preview"),
        )


@dataclass
class WeaponState:
    """Состояние оружия: база + множество установленных тегов (+ фактический gunid)."""

    base: str
    tags: set = field(default_factory=set)
    gunid: str = ""
    applied_ids: list = field(default_factory=list)

    @property
    def tagset(self) -> frozenset:
        return frozenset(self.tags)


# ---------------------------------------------------------------------------
# Загрузка / валидация конфига
# ---------------------------------------------------------------------------

def load_config(source: Union[str, Path, dict]) -> dict:
    if isinstance(source, dict):
        return source
    path = Path(source)
    with path.open(encoding="utf-8") as f:
        return json.load(f)


class ConfigError(Exception):
    pass


# ---------------------------------------------------------------------------
# Умная система превью
# ---------------------------------------------------------------------------

class PreviewResolver:
    """
    Подбор картинки для набора тегов.

    Приоритеты:
      1. Явное превью апгрейда (upgrade.preview).
      2. Точное совпадение ключа комбинации тегов ("dovetail|receiver_rail").
      3. Максимальное пересечение ключа с текущим набором тегов
         (чем больше тегов покрыто, тем специфичнее картинка).
      4. Превью любого одиночного тега из набора.
      5. Превью базы.
    """

    def __init__(self, weapons_cfg: dict):
        self._weapons = weapons_cfg or {}

    # --- helpers -----------------------------------------------------------
    def _weapon(self, base: str) -> dict:
        return self._weapons.get(base, {})

    def base_preview(self, base: str) -> Optional[str]:
        return self._weapon(base).get("preview")

    def _tag_previews(self, base: str) -> list:
        """[(frozenset(тегов_ключа), путь), ...] по всем тегам базы."""
        out = []
        for tag_name, tag_cfg in (self._weapon(base).get("tags") or {}).items():
            previews = tag_cfg.get("previews") if isinstance(tag_cfg, dict) else None
            if not previews:
                # допустим короткий вид: "tag": "path.png"
                if isinstance(tag_cfg, str):
                    out.append((frozenset([tag_name]), tag_cfg))
                continue
            for key, path in previews.items():
                tags = frozenset(t.strip() for t in key.split("|") if t.strip())
                out.append((tags, path))
        return out

    # --- public ------------------------------------------------------------
    def resolve(self, base: str, tags: Iterable[str],
                explicit: Optional[str] = None) -> Optional[str]:
        if explicit:
            return explicit
        tags = set(tags)
        candidates = self._tag_previews(base)

        # 1) точное совпадение комбинации
        for key_tags, path in candidates:
            if key_tags == frozenset(tags):
                return path

        # 2) максимально специфичное покрытие (ключ ⊆ текущих тегов, больше тегов = лучше)
        covered = [(len(k), p) for k, p in candidates if k and k <= tags]
        if covered:
            covered.sort(key=lambda x: -x[0])
            return covered[0][1]

        # 3) пересечение с любым тегом (частичное совпадение комбинации)
        intersecting = [(len(k & tags), len(k), p)
                        for k, p in candidates if k & tags]
        if intersecting:
            intersecting.sort(key=lambda x: (-x[0], x[1]))
            return intersecting[0][2]

        # 4) превью базы
        return self.base_preview(base)


# ---------------------------------------------------------------------------
# Верстак
# ---------------------------------------------------------------------------

class UpgradeBench:
    def __init__(self, config: Union[str, Path, dict]):
        cfg = load_config(config)
        self._weapons_cfg = cfg.get("weapons", {})
        self._upgrades = [Upgrade.from_dict(u) for u in cfg.get("upgrades", [])]
        self._by_id = {u.id: u for u in self._upgrades}
        self._by_base = {}
        for u in self._upgrades:
            self._by_base.setdefault(u.base, []).append(u)

        # индекс gunid -> состояние (все известные варианты оружия)
        self._gunid_index = {}
        for base, wcfg in self._weapons_cfg.items():
            self._gunid_index[base] = WeaponState(base=base, tags=set(), gunid=base)
        for u in self._upgrades:
            self._gunid_index[u.result_gunid] = WeaponState(
                base=u.base, tags=set(u.add_tags), gunid=u.result_gunid,
                applied_ids=[u.id],
            )
        # комбинированные варианты: один gunid может нести несколько тегов —
        # они описаны в add_tags самого апгрейда, так что индекс уже корректен.
        # Дополнительно: если у оружия с несколькими тегами нет своего gunid,
        # состояние собирается из нескольких апгрейдов (цепочка применяется
        # последовательно через apply()).

        self.previews = PreviewResolver(self._weapons_cfg)

        self._validate()

    # --- валидация ----------------------------------------------------------
    def _validate(self):
        ids = [u.id for u in self._upgrades]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            raise ConfigError(f"Дублирующиеся id апгрейдов: {sorted(dupes)}")
        for u in self._upgrades:
            if u.base not in self._weapons_cfg:
                raise ConfigError(
                    f"Upgrade '{u.id}': база '{u.base}' не описана в weapons")
            # все требуемые/конфликтующие теги должны быть либо add_tags
            # каких-то апгрейдов этой базы, либо описаны в weapons[base].tags
            known = set(self._weapons_cfg[u.base].get("tags", {}).keys())
            for other in self._by_base.get(u.base, []):
                known |= set(other.add_tags)
            for t in (u.requires_tags | u.conflict_tags):
                if t not in known:
                    raise ConfigError(
                        f"Upgrade '{u.id}': неизвестный тег '{t}' в "
                        f"requires_tags/conflict_tags (база '{u.base}')")

    # --- состояние ----------------------------------------------------------
    def state_from_gunid(self, gunid: str) -> Optional[WeaponState]:
        """Текущее состояние оружия по его фактическому gunid."""
        st = self._gunid_index.get(gunid)
        if st is None:
            return None
        return WeaponState(base=st.base, tags=set(st.tags), gunid=st.gunid,
                           applied_ids=list(st.applied_ids))

    def empty_state(self, base: str) -> WeaponState:
        if base not in self._weapons_cfg:
            raise ConfigError(f"Неизвестная база '{base}'")
        return WeaponState(base=base, tags=set(), gunid=base)

    # --- проверка применимости (ТЕПЕРЬ ПО ТЕГАМ, не по gunid) ---------------
    def status(self, state: WeaponState, upgrade: Upgrade) -> str:
        """'available' | 'applied' | 'locked' | 'conflict' | 'wrong_base'"""
        if upgrade.base != state.base:
            return "wrong_base"
        if upgrade.add_tags and upgrade.add_tags <= state.tagset:
            return "applied"                      # теги уже стоят — повторно не ставим
        if upgrade.conflict_tags & state.tagset:
            return "conflict"
        if not (upgrade.requires_tags <= state.tagset):
            return "locked"
        return "available"

    def _upgrades_for(self, state: WeaponState) -> list:
        return self._by_base.get(state.base, [])

    def available_upgrades(self, state: WeaponState) -> list:
        return [u for u in self._upgrades_for(state)
                if self.status(state, u) == "available"]

    def applied_upgrades(self, state: WeaponState) -> list:
        return [u for u in self._upgrades_for(state)
                if self.status(state, u) == "applied"]

    def unavailable_upgrades(self, state: WeaponState) -> list:
        return [(u, self.status(state, u)) for u in self._upgrades_for(state)
                if self.status(state, u) in ("locked", "conflict")]

    # --- применение ----------------------------------------------------------
    def apply(self, state: WeaponState, upgrade_id: str) -> WeaponState:
        u = self._by_id.get(upgrade_id)
        if u is None:
            raise ConfigError(f"Апгрейд '{upgrade_id}' не найден")
        st = self.status(state, u)
        if st == "applied":
            # идемпотентно: повторный проход не ставит тег второй раз
            return state
        if st != "available":
            raise ConfigError(f"Апгрейд '{upgrade_id}' недоступен: {st}")
        return WeaponState(
            base=state.base,
            tags=set(state.tags) | set(u.add_tags),
            gunid=u.result_gunid,          # замена gunid сохранена
            applied_ids=state.applied_ids + [u.id],
        )

    # --- превью ---------------------------------------------------------------
    def preview_for(self, state: WeaponState) -> Optional[str]:
        return self.previews.resolve(state.base, state.tags)

    def preview_for_upgrade(self, upgrade_id: str) -> Optional[str]:
        u = self._by_id[upgrade_id]
        return self.previews.resolve(u.base, u.add_tags, explicit=u.preview)

    # --- удобства для UI ------------------------------------------------------
    def tag_label(self, base: str, tag: str) -> str:
        tc = (self._weapons_cfg.get(base, {}).get("tags") or {}).get(tag)
        if isinstance(tc, dict):
            return tc.get("label", tag)
        return tag

    def weapon_name(self, base: str) -> str:
        return self._weapons_cfg.get(base, {}).get("name", base)


# ---------------------------------------------------------------------------
# Демонстрация / самопроверка
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    bench = UpgradeBench(Path(__file__).with_name("upgrades.json"))

    print("=== Старт: база fzbe:akm ===")
    s = bench.empty_state("fzbe:akm")
    print("gunid:", s.gunid, "| теги:", sorted(s.tags),
          "| превью:", bench.preview_for(s))
    print("доступно:", [u.id for u in bench.available_upgrades(s)])

    print("\n=== Ставим боковую планку (dovetail) ===")
    s = bench.apply(s, "akm_dovetail")
    print("gunid:", s.gunid, "| теги:", sorted(s.tags),
          "| превью:", bench.preview_for(s))
    print("доступно:", [u.id for u in bench.available_upgrades(s)])
    print("уже применено:", [u.id for u in bench.applied_upgrades(s)],
          "-> планка повторно НЕ предложится")

    print("\n=== Повторный проход верстака по той же базе ===")
    again = bench.state_from_gunid("fzbe:akm_dovetail")
    print("состояние восстановлено по gunid:", again.gunid, sorted(again.tags))
    print("доступно:", [u.id for u in bench.available_upgrades(again)])

    print("\n=== Ставим планку на коробку (требует dovetail) ===")
    s = bench.apply(s, "akm_dovetail_receiver_rail")
    print("gunid:", s.gunid, "| теги:", sorted(s.tags),
          "| превью:", bench.preview_for(s))

    print("\n=== Проверяем блокировки ===")
    fresh = bench.empty_state("fzbe:akm")
    for u, reason in bench.unavailable_upgrades(fresh):
        print(f"  {u.id}: {reason}")
