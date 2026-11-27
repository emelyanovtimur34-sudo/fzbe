# Верстак модернизации — теговая (tag-based) логика

## Файлы
- `upgrade_bench.py` — ядро верстака (`UpgradeBench`, `WeaponState`, `Upgrade`, `PreviewResolver`)
- `upgrades.json` — конфиг: оружие (база + теги + превью) и список апгрейдов

## Главное изменение: проверка по тегам, а не по gunid

Раньше каждый апгрейд проверялся относительно конкретного gunid результата,
из-за чего для одного оружия приходилось плодить копии апгрейдов под каждый
вариант (`fzbe:akm_dovetail`, `fzbe:akm_dovetail_v2`, ...).

Теперь апгрейд описывается один раз относительно **базы** и **тегов**:

```json
{
  "id": "akm_dovetail",
  "base": "fzbe:akm",              // база, к которой относится апгрейд
  "result_gunid": "fzbe:akm_dovetail",  // замена gunid СОХРАЕНА (детали = build-in attachments)
  "add_tags": ["dovetail"],        // что вносит апгрейд
  "requires_tags": [],             // что должно уже стоять
  "conflict_tags": ["receiver_rail"],   // с чем несовместим
  "cost_rub": 1500,
  "description": "...",
  "preview": "..."                 // необязательно: явная картинка для этого апгрейда
}
```

Статус апгрейда (`UpgradeBench.status`) считается от множества тегов состояния:

| статус      | условие                                                        |
|-------------|----------------------------------------------------------------|
| `applied`   | `add_tags ⊆ текущие теги` → повторно НЕ ставится               |
| `conflict`  | есть пересечение с `conflict_tags`                             |
| `locked`    | не выполнены `requires_tags`                                   |
| `available` | можно применять                                               |

### Защита от повторной установки (пример из задачи)
База `fzbe:akm` → апгрейд даёт `fzbe:akm_dovetail` + тег `dovetail`.
Следующий апгрейд `fzbe:akm_dovetail_receiver` опирается на ту же базу и видит
уже применённый тег `dovetail` через `requires_tags`, а сам `akm_dovetail`
переходит в статус `applied` и при повторном проходе верстака планка случайно
не установится ещё раз. `apply()` идемпотентен для применённых апгрейдов.

Логика замены gunid сохранена: состояние хранит и теги, и фактический gunid;
при применении gunid меняется на `result_gunid`, восстановление состояния —
через `state_from_gunid()`.

## Умная система превью

В `weapons[base]`:
- `preview` — картинка базовой модели (отдельно, как требовалось);
- `tags.<tag>.previews` — словарь «комбинация тегов через | → путь к png»:

```json
"tags": {
  "dovetail": {
    "label": "Боковая планка",
    "previews": {
      "dovetail": "assets/preview/fzbe_akm_dovetail.png",
      "dovetail|receiver_rail": "assets/preview/fzbe_akm_dovetail_receiver.png"
    }
  }
}
```

Порядок выбора картинки (`PreviewResolver.resolve`):
1. явное `preview` апгрейда (если задано);
2. точное совпадение комбинации тегов состояния с ключом;
3. самый специфичный ключ, полностью покрытый текущими тегами;
4. ключ с наибольшим пересечением с текущими тегами;
5. превью базы.

То есть для одиночного тега достаточно одной картинки, а для связок тегов
дописывается отдельный ключ — картинка подбирается автоматически.

## Быстрый старт

```bash
python upgrade_bench.py   # демо-прогон сценария из upgrades.json
```

```python
from upgrade_bench import UpgradeBench

bench = UpgradeBench("upgrades.json")
state = bench.state_from_gunid(player_gunid) or bench.empty_state("fzbe:akm")

for u in bench.available_upgrades(state):     # показываем в UI только применимое
    print(u.id, bench.preview_for_upgrade(u.id))

state = bench.apply(state, "akm_dovetail")    # gunid заменится, тег добавится
print(bench.preview_for(state))               # умное превью текущего состояния
```

## Валидация конфига
При загрузке проверяются: уникальность `id`, наличие базы в `weapons`,
известность всех тегов из `requires_tags`/`conflict_tags` (описан в `tags`
базы или добавляется каким-то апгрейдом этой базы). Ошибки — `ConfigError`
с понятным текстом, чтобы опечатки в json ловились сразу.
