"""One guide report, ordered tour values, one shared delivery receipt."""
import csv
import io
import json
import os
from datetime import datetime
from calendar_history.monitor import TOURS, ROOT, TZ, build_rows, write_csv
from seats.monitor import collect, save_json
from monitor import write_text
from telegram_report import send_message
from calendar_history.schedule import observation_id

DIRECTORY = ROOT / 'data/calendar_history/joint'
URL = 'https://github.com/AntonioSkin/tripster-visitors-monitor/blob/main/data/calendar_history/yulia/summary.csv'


def format_values(groups):
    return ' '.join(('' if index == 0 else '-') + ('—' if value is None else str(value))
                    for index, values in enumerate(groups) for value in (values or [None]))


def merge_rows(by_tour, day):
    selected = [[r for r in rows if r['observed'] == day] for rows in by_tour]
    days = sorted({r['departure'] for rows in selected for r in rows})
    result = []
    for departure in days:
        groups = [sorted([r for r in rows if r['departure'] == departure], key=lambda r:r['time']) for rows in selected]
        flat = [r for g in groups for r in g]
        # Compare matching times only. Removed times are closed, not sold;
        # newly published times have no previous count and do not hide other sales.
        deltas = [r['daily_decrease'] for r in flat if r['daily_decrease'] is not None]
        totals = [r['total_decrease'] for r in flat]
        result.append({'observed':day, 'departure':departure,
            'initial':format_values([[r['initial'] for r in g] for g in groups]),
            'remaining':format_values([[r['remaining'] for r in g] for g in groups]),
            'final_remaining':format_values([[r['final_remaining'] for r in g] for g in groups]),
            'daily':sum(deltas) if deltas else None,
            'total':sum(totals) if totals and all(v is not None for v in totals) else None,
            'changed':any(v is not None and v != 0 for v in deltas)})
    return result


def save_table(path, rows):
    out=io.StringIO(); writer=csv.writer(out)
    writer.writerow(['Дата выезда','Остаток','Чистое уменьшение с начала','Чистое уменьшение с прошлого замера','Дата замера','Начальный остаток','Конечный остаток'])
    for row in rows:
        departure = datetime.fromisoformat(row['departure']).strftime('%d-%m-%Y')
        observed = datetime.fromisoformat(row['observed']).strftime('%d-%m-%Y')
        writer.writerow([departure] + [row[k] if row[k] is not None else '—'
                                      for k in ('remaining','total','daily')] + [observed, row['initial'] if row['initial'] is not None else '—', row['final_remaining']])
    write_text(path,'\ufeff'+out.getvalue())


def save_group_tables(directory, all_rows):
    history = []
    for observed in sorted({r['observed'] for rows in all_rows for r in rows}):
        history.extend(merge_rows(all_rows, observed))
    latest = {r['departure']: r for r in history}
    save_table(directory / 'history.csv', history)
    save_table(directory / 'summary.csv', [latest[k] for k in sorted(latest)])



def places_word(count):
    if 11 <= count % 100 <= 14:
        return 'мест'
    return 'место' if count % 10 == 1 else 'места' if count % 10 in (2, 3, 4) else 'мест'


GROUPS = [
    {'key': 'yulia', 'name': 'Юлия', 'tours': TOURS},
    {'key': 'dmitry', 'name': 'Дмитрий', 'tours': [
        {'id': value, 'guide': 'Дмитрий'} for value in (57434, 85543, 55575, 54971)
    ]},
]


def group_url(group):
    return URL.replace('/yulia/', '/' + group['key'] + '/')


def changed_departures(current):
    return sorted({r['departure'] for rows in current.values() for r in rows
                   if r['daily'] is not None and r['daily'] != 0})


def report_text(current):
    lines = ['Задача 3 — остатки мест', '']
    dates = changed_departures(current)
    for departure in dates:
        lines.append(datetime.fromisoformat(departure).strftime('%d.%m.%Y') + ':')
        for group in GROUPS:
            row = next((r for r in current[group['key']] if r['departure'] == departure), None)
            delta = row['daily'] if row else None
            total = row['total'] if row else None
            cumulative = str(total) if total is not None else '—'
            if delta is None:
                lines.append(f"{group['name']} — нет сравнения (всего {cumulative})")
                continue
            action = 'продано' if delta >= 0 else 'добавлено'
            lines.append(f"{group['name']} — {action} {abs(delta)} {places_word(abs(delta))} "
                         f"(всего {cumulative})")
        lines.append('')
    if not dates:
        compared = [group['name'] for group in GROUPS if any(
            r['daily'] is not None for r in current[group['key']]
        )]
        if len(compared) == len(GROUPS):
            return 'Задача 3 — проверка выполнена.\nПо Юлии и Дмитрию изменений нет.'
        return ('Задача 3 — проверка выполнена.\n'
                'Остатки сохранены. Пока недостаточно данных для сравнения по обоим гидам.')
    lines.append('Все актуальные данные — в таблицах.')
    for group in GROUPS:
        lines.extend([group['name'], group_url(group)])
    return '\n'.join(lines)


def report_messages(text, limit=4000):
    if len(text) <= limit:
        return [text]
    title, *blocks = text.split('\n\n')
    # Keep each date and both guides together. Leave room for part numbering.
    budget = limit - len(title) - 40
    parts = []
    current = []
    length = 0
    for block in blocks:
        extra = len(block) + (2 if current else 0)
        if current and length + extra > budget:
            parts.append('\n\n'.join(current))
            current, length = [], 0
        length += len(block) + (2 if current else 0)
        current.append(block)
    if current:
        parts.append('\n\n'.join(current))
    return [f'{title} ({index}/{len(parts)})\n\n{body}'
            for index, body in enumerate(parts, 1)]


def due_observation(now, directory=DIRECTORY):
    observation = observation_id(now)
    if observation is None:
        return None
    if (directory / 'telegram' / f'{observation}.json').exists():
        return None
    # The existing daily report counts as the morning report on migration day.
    if observation.endswith('T11:00') and (directory / 'telegram' / f'{observation[:10]}.json').exists():
        return None
    return observation


def interval_rows(snapshots):
    return build_rows(snapshots, intervals=True)


def run(now=None, collect_fn=None, send_fn=None, *, collect_only=False, deliver_only=False):
    now = now or datetime.now(TZ)
    day = now.date().isoformat()
    observation = due_observation(now, DIRECTORY)
    if observation is None:
        print('Время замера ещё не наступило или отчёт уже отправлен.')
        return
    receipt = DIRECTORY / 'telegram' / f'{observation}.json'
    current, failed = {}, []
    for group in GROUPS:
        group_directory = ROOT / 'data/calendar_history' / group['key']
        all_rows = []
        for tour in group['tours']:
            # Dmitry starts fresh; do not reuse the archived 57434 campaign.
            directory = (ROOT / 'data/calendar_history' / str(tour['id'])
                         if group['key'] == 'yulia'
                         else group_directory / 'tours' / str(tour['id']))
            path = directory / 'measurements' / f'{observation}.json'
            try:
                if not path.exists():
                    if deliver_only:
                        raise ValueError('Нет сохранённого снимка экскурсии')
                    snapshot = (collect_fn or collect)(tour, full_calendar=True)
                    if snapshot['date_from'] != day:
                        raise ValueError('Дата замера изменилась')
                    snapshot['observation_id'] = observation
                    save_json(path, snapshot)
                if collect_only:
                    continue
                snapshots = [json.loads(p.read_text()) for p in sorted((directory / 'daily').glob('*.json'))]
                snapshots += [json.loads(p.read_text()) for p in sorted((directory / 'measurements').glob('*.json'))]
                rows = interval_rows(snapshots)
                all_rows.append(rows)
                write_csv(directory / 'history.csv', rows)
                latest = {(r['departure'], r['time']): r for r in rows}
                write_csv(directory / 'summary.csv', list(latest.values()))
            except Exception as exc:
                print(f"Задача 3: экскурсия {tour['id']}: {type(exc).__name__}", flush=True)
                failed.append(tour['id'])
        if len(all_rows) != len(group['tours']):
            continue
        save_group_tables(group_directory, all_rows)
        current[group['key']] = merge_rows(all_rows, observation)
    if failed:
        save_json(DIRECTORY / 'status.json', {'ok': False, 'failed': failed, 'checked_at': now.isoformat()})
        raise RuntimeError('Неполный общий сбор; отправка при следующем запуске')
    if collect_only:
        return
    text = report_text(current)
    write_text(DIRECTORY / 'latest.txt', text + '\n')
    changes = bool(changed_departures(current))
    if changes:
        progress_path = DIRECTORY / 'delivery_progress' / f'{observation}.json'
        if progress_path.exists():
            progress = json.loads(progress_path.read_text())
        else:
            progress = {'messages': report_messages(text), 'sent': 0}
        messages = progress['messages']
        for index in range(progress['sent'], len(messages)):
            (send_fn or send_message)(os.environ['TELEGRAM_BOT_TOKEN'],
                                     os.environ['TELEGRAM_CHAT_ID'], messages[index])
            if len(messages) > 1:
                progress['sent'] = index + 1
                save_json(progress_path, progress)
    completed = datetime.now(TZ).isoformat()
    evidence = {'completed_at': completed, 'observation_id': observation,
                'tours': [t['id'] for g in GROUPS for t in g['tours']],
                'changes_detected': changes, 'delivery_required': changes, 'delivery_complete': True,
                'notification': 'sent' if changes else 'suppressed_no_changes'}
    if changes:
        evidence['sent_at'] = completed
    save_json(receipt, evidence)
    save_json(DIRECTORY / 'status.json', {'ok': True, 'checked_at': datetime.now(TZ).isoformat(),
                                        'dates': {key: len(rows) for key, rows in current.items()}})
    if not changes:
        print('Задача 3: полный замер сохранён; уведомление не требуется.')

