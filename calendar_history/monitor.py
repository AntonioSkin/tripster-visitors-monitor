"""Daily immutable full-calendar snapshots and net availability changes."""
import csv
import io
import json
import os
import sys
from datetime import datetime, date, timedelta
from monitor import ROOT, write_text
from seats.monitor import collect, TZ, save_json, experience_label
from telegram_report import send_message

TOURS = [
    {'id': 51192, 'title': 'Всё включено: магия Чёрного и Чарынского каньонов, экзотика озёр Кольсай и Каинды', 'guide': 'Юлия'},
    {'id': 96862, 'title': 'Комфорт-маршрут по озёрам Каинды, Кольсай и Чарынскому каньону', 'guide': 'Юлия'},
    {'id': 53900, 'title': 'Чарынский и Лунный каньоны + озеро Кольсай: групповое фотопутешествие по окрестностям Алматы', 'guide': 'Юлия'},
]
TOUR = next(t for t in TOURS if t['id'] == int(os.environ.get('CALENDAR_TOUR_ID', TOURS[0]['id'])))
DIRECTORY = ROOT / f"data/calendar_history/{TOUR['id']}"
REPORT_URL = f"https://github.com/AntonioSkin/tripster-visitors-monitor/blob/main/data/calendar_history/{TOUR['id']}/summary.csv"


def run_all(module):
    # Separate processes keep paths, receipts and baselines isolated by tour.
    import subprocess
    failed = []
    for tour in TOURS:
        env = dict(os.environ, CALENDAR_TOUR_ID=str(tour['id']))
        result = subprocess.run([sys.executable, '-m', module, '--single'], env=env)
        if result.returncode:
            failed.append(tour['id'])
    if failed:
        raise RuntimeError(f"Не завершены экскурсии: {failed}")


def capacity_reductions(previous, current):
    """Infer a shared limit cut from matching times on >=3 distinct dates.

    Each call belongs to one tour and one pair of consecutive measurements.
    Missing/new slots never vote. A larger drop retains its excess as sales.
    """
    votes = {}
    for key, slot in current.items():
        old = previous.get(key)
        if old is None:
            continue
        decrease = old['available'] - slot['available']
        if decrease > 0:
            votes.setdefault(key[11:], {}).setdefault(decrease, set()).add(key[:10])
    cuts = {}
    for time, decreases in votes.items():
        candidates = [(len(days), decrease) for decrease, days in decreases.items()
                      if len(days) >= 3]
        if candidates:
            # Prefer the most widely repeated cut, then the smaller correction.
            cuts[time] = max(candidates, key=lambda item: (item[0], -item[1]))[1]
    return {key: cuts[key[11:]] for key, slot in current.items()
            if key in previous and key[11:] in cuts
            and previous[key]['available'] - slot['available'] >= cuts[key[11:]]}


def build_rows(snapshots, *, intervals=False):
    baselines, last_available, rows = {}, {}, []
    corrections = {}
    previous = {}
    previous_day = None
    expired = set()
    order = (lambda s: s.get('checked_at', s['date_from'])) if intervals else (lambda s: s['date_from'])
    for snapshot in sorted(snapshots, key=order):
        day = snapshot['date_from']
        observed = snapshot.get('observation_id', day) if intervals else day
        current = {s['key']: s for s in snapshot['slots']}
        yesterday = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
        adjustments = capacity_reductions(previous, current)
        # A repeated increase is the reverse of a repeated reduction.
        # Keep the residual change separate from the capacity adjustment.
        for key, increase in capacity_reductions(current, previous).items():
            adjustments[key] = -increase
        for key, slot in current.items():
            baselines.setdefault(key, (observed, slot['available']))
            corrections[key] = corrections.get(key, 0) + adjustments.get(key, 0)
            last_available[key] = slot['available']
        # Keep absent departures explicitly unknown, and all historical rows forever.
        for key in sorted(baselines):
            if key[:10] < day:
                if key in expired:
                    continue
                # Finalize once even if no observation was made on departure day.
                expired.add(key)
            first_day, original_initial = baselines[key]
            initial = original_initial - corrections.get(key, 0)
            slot = current.get(key) if key[:10] >= day else None
            available = slot['available'] if slot else None
            old = previous.get(key)
            daily = (old['available'] - available - adjustments.get(key, 0)
                     if old and slot and (intervals or previous_day == yesterday) else None)
            rows.append({'observed': observed, 'departure': key[:10], 'time': key[11:],
                         'first_seen': first_day, 'initial': initial, 'remaining': available,
                         'daily_decrease': daily,
                         'total_decrease': initial - last_available[key],
                         'status': 'observed' if slot else 'not_published',
                         'final_remaining': last_available[key] if not slot or available == 0 else None})
        previous, previous_day = current, day
    return rows


HEADERS = {'observed': 'Дата замера', 'departure': 'Дата выезда', 'time': 'Время',
           'first_seen': 'Первый замер', 'initial': 'Начальный остаток', 'remaining': 'Остаток',
           'daily_decrease': 'Чистое уменьшение за сутки', 'total_decrease': 'Чистое уменьшение с начала',
           'status': 'Статус', 'final_remaining': 'Конечный остаток'}


CSV_HEADERS = {k: v for k, v in HEADERS.items() if k not in {'time', 'first_seen', 'status'}}


def group_rows(rows):
    """One row per observation/departure date; values follow departure time order."""
    groups = {}
    for row in rows:
        groups.setdefault((row['observed'], row['departure']), []).append(row)
    result = []
    for key in sorted(groups):
        slots = sorted(groups[key], key=lambda r: r['time'])
        row = {'observed': key[0], 'departure': key[1]}
        for field in HEADERS:
            if field not in row:
                row[field] = ' '.join('—' if r.get(field) is None else str(r[field]) for r in slots)
        result.append(row)
    return result


def write_csv(path, rows):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(CSV_HEADERS.values())
    for row in group_rows(rows):
        writer.writerow([row[k] if row[k] is not None else '' for k in CSV_HEADERS])
    write_text(path, '\ufeff' + buf.getvalue())


def summary_text(snapshot, rows):
    today = [r for r in rows if r['observed'] == snapshot['date_from']]
    comparable = [r for r in today if r['daily_decrease'] is not None]
    changed = [r for r in comparable if r['daily_decrease'] != 0]
    new = [r for r in today if r['first_seen'] == snapshot['date_from']]
    lines = ['Задача 3 — ежедневная история мест', experience_label(TOUR),
             f'Новых выездов с начальным остатком: {len(new)}.']
    if comparable:
        lines.append(f"Чистое уменьшение за сутки: {sum(r['daily_decrease'] for r in comparable):+d} мест по {len(comparable)} сравнимым выездам.")
    else:
        lines.append('Сравнения за сутки пока нет: нужен замер за вчера.')
    changed_dates = {r['departure'] for r in changed}
    grouped = [r for r in group_rows(today) if r['departure'] in changed_dates]
    shown = 0
    for r in grouped:
        line = f"{r['departure']} ({r['time']}): осталось {r['remaining']}; уменьшение {r['daily_decrease']}"
        if len('\n'.join(lines)) + len(line) > 3100:
            break
        lines.append(line)
        shown += 1
    if shown < len(grouped):
        lines.append(f'Ещё дат с изменениями: {len(grouped) - shown}; все — в таблице.')
    lines.append(REPORT_URL)
    return '\n'.join(lines)


def run(directory=DIRECTORY, now=None, collect_fn=None, send_fn=send_message):
    now = now or datetime.now(TZ)
    today = now.astimezone(TZ).date().isoformat()
    if os.environ.get('GITHUB_EVENT_NAME') == 'schedule' and now.astimezone(TZ).hour < 8:
        return
    receipt = directory / 'telegram' / f'{today}.json'
    if receipt.exists():
        print('Задача 3: сегодняшний замер и отправка уже выполнены.')
        return
    token, chat = os.environ.get('TELEGRAM_BOT_TOKEN', ''), os.environ.get('TELEGRAM_CHAT_ID', '')
    if not token or not chat:
        raise RuntimeError('Не заданы секреты Telegram')
    path = directory / 'daily' / f'{today}.json'
    try:
        if path.exists():
            snapshot = json.loads(path.read_text())
        else:
            snapshot = (collect_fn or (lambda: collect(TOUR, full_calendar=True)))()
            if snapshot['date_from'] != today:
                raise ValueError('Неверная дата снимка')
            save_json(path, snapshot)
        snapshots = [json.loads(p.read_text()) for p in sorted((directory / 'daily').glob('*.json'))]
        rows = build_rows(snapshots)
        write_csv(directory / 'history.csv', rows)
        # Latest observation for every departure, including dates that have already passed.
        latest = {}
        for row in rows:
            latest[(row['departure'], row['time'])] = row
        write_csv(directory / 'summary.csv', [latest[k] for k in sorted(latest)])
        text = summary_text(snapshot, rows)
        write_text(directory / 'latest.txt', text + '\n')
        send_fn(token, chat, text)
        save_json(receipt, {'sent_at': datetime.now(TZ).isoformat(), 'snapshot': path.name})
        save_json(directory / 'status.json', {'ok': True, 'checked_at': snapshot['checked_at'], 'slots': len(snapshot['slots']), 'date_to': snapshot['date_to']})
        print(f"Задача 3: сохранены {len(snapshot['slots'])} выездов до {snapshot['date_to']}; Telegram подтвердил отправку.")
    except Exception:
        save_json(directory / 'status.json', {'ok': False, 'attempted_at': now.isoformat(), 'message': 'Замер или доставка не завершены; история сохранена, следующая попытка повторит задачу.'})
        raise


if __name__ == '__main__':
    try:
        if '--single' in sys.argv:
            run()
        else:
            from calendar_history.combined import run as run_combined
            started_at = os.environ.get('TASK3_STARTED_AT')
            run_combined(
                now=datetime.fromisoformat(started_at) if started_at else None,
                collect_only='--collect-only' in sys.argv,
                deliver_only='--deliver-only' in sys.argv,
            )
    except Exception:
        print('Задача 3 не завершена; см. status.json и журнал календаря.')
        sys.exit(1)

