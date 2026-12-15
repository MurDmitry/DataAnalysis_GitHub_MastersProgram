# GH Archive: активность в течение дня и аномалии

Задачи:
1. Суточный профиль активности (по часам UTC): когда активность выше/ниже, как меняется доля «рабочих» событий.
2. Всплески и аномалии в 5-минутном ряду (медиана + MAD), с разбором, кто их дал.
3. Сравнение будни / выходной / праздник (2015-01-14, 2015-01-17, 2015-01-01).

## Установка (Windows, PowerShell)
```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

## ClickHouse
Вариант А - сервер в Docker:
```powershell
docker run -d --name ch -p 8123:8123 -p 9000:9000 clickhouse/clickhouse-server
```
Подключение по умолчанию: `localhost:8123`, пользователь `default` без пароля, база `gh`
(меняется переменными `CH_HOST`, `CH_PORT`, `CH_USER`, `CH_PASSWORD`, `CH_DATABASE`).

Вариант Б - без сервера, встроенный ClickHouse (тот же SQL):
```powershell
$env:CH_MODE = "chdb"
```

## Запуск
```powershell
python download.py              # 72 файла (3 дня x 24 часа) в data/
python load_clickhouse.py       # парсинг, фильтрация полей, вставка в таблицу events
python analyze.py               # графики, CSV и REPORT.md в output/
```
- `download.py` докачивает: готовые файлы пропускает, при обрыве просто запустите снова.
- `load_clickhouse.py` идемпотентен (таблица `loaded_files` + ReplacingMergeTree); `--reset` пересоздаёт таблицы.
- Другие дни: поменяйте `DAYS` в `config.py` (дата -> категория) и скачайте их: `python download.py --days 2015-01-21`.

## Проверка без интернета
```powershell
python make_synthetic.py --out data_synth --base 1500
$env:GH_DATA_DIR="data_synth"; $env:GH_OUT_DIR="output_synth"; $env:GH_SYNTHETIC="1"; $env:CH_MODE="chdb"
python load_clickhouse.py --reset; python analyze.py
```
Синтетика только для проверки кода: на графиках стоит пометка, выводы о GitHub по ней делать нельзя.

## Что лежит в ClickHouse
Таблица `events` (одно событие = одна строка): `event_id, type, created_at, day, hour, day_label,
actor_id, actor_login, repo_id, repo_name, push_size, ref_type`.
Остальные поля JSON (сотни ссылок, тексты) не хранятся.

## Ограничения
- Время только в UTC; часовой пояс пользователя неизвестен, поэтому «ночью работают» проверяется
  лишь как «ночью по UTC активность выше/ниже», а не как ночная работа конкретных людей.
- Один день на категорию: сравнение будни/выходной/праздник описательное, статистическую проверку
  гипотезы оно не заменяет (нужно хотя бы 2-3 дня на категорию).
- «Рабочие» события (push, PR, issues, комментарии) - прокси, а не прямое измерение работы.
- Порог аномалии (|z| > 3.5 и отклонение > 15%) эвристический; настраивается в `analyze.py`.
