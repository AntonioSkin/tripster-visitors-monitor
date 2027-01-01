"""Task 8: monthly live counters, immutable snapshots and two Telegram reports."""
import json
import os
import re
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from monthly_reports.store import GitHubStore
from monthly_reports.deliver import deliver, request_json

ROOT = Path(__file__).resolve().parents[1]
TZ = ZoneInfo('Asia/Almaty')
CONFIG = json.loads((ROOT / 'monthly_reports/config.json').read_text())


def snapshot(which):
    return {'date': '2026-12-03' if which == 'current' else '2026-11-01',
            'tours': {str(t['id']): t[which] for t in CONFIG['tours']},
            'guides': {g['name']: g[which] for g in CONFIG['guides']},
            'source': 'User-approved baseline from live public pages and supplied November screenshots'}


def reports(current, previous):
    d = date.fromisoformat(current['date'])
    days = (d - date.fromisoformat(previous['date'])).days
    lines = [d.strftime('%d.%m.%Y'), '', 'ВСЕ ЛОКАЦИИ отдельно', '']
    ranked_tours = sorted(CONFIG['tours'], key=lambda tour: current['tours'][str(tour['id'])], reverse=True)
    for tour in ranked_tours:
        key = str(tour['id']); n = current['tours'][key]; old = previous['tours'][key]
        lines.append(f"{tour['name']} — {n} ({n-old:+d})")
    total = sum(current['tours'].values()); old = sum(previous['tours'].values())
    lines += ['', f'Всего — {total:,} ({total-old:+d}).'.replace(',', ' ')]
    lines += ['', 'Прирост относительно ' + date.fromisoformat(previous['date']).strftime('%d.%m.%Y') + '.']
    first = '\n'.join(lines)
    a, b = current['guides'], previous['guides']
    ours = ['Антон', 'Кристина', 'Яна', 'Фил']; rivals = ['Юля', 'Дима']
    def delta(names):
        return sum(a[n]-b[n] for n in names)
    ours_total = sum(a[n] for n in ours)
    rivals_total = sum(a[n] for n in rivals)
    rows = [
        (ours_total, ['Антон и Крис и Яна и Фил',
                      ' + '.join(str(a[n]) for n in ours),
                      f"={ours_total:,} ({delta(ours):+d})".replace(',', ' ')]),
        (rivals_total, ['Юля и Дима ' + ' + '.join(str(a[n]) for n in rivals),
                        f"={rivals_total} ({delta(rivals):+d})"]),
    ]
    for guide in CONFIG['guides']:
        name = guide['name']
        if name not in ours and name not in rivals:
            rows.append((a[name], [f'{name} {a[name]} ({a[name]-b[name]:+d})']))
    lines = [d.strftime('%d.%m') + f' (за {days} дня)', '']
    for _, block in sorted(rows, key=lambda row: row[0], reverse=True):
        lines.extend(block)
    denominator = sum(a[n]-b[n] for n in a)
    share = str(round(100*delta(ours)/denominator)) + '%' if denominator > 0 else 'не рассчитывается'
    lines += ['', f'Наша доля {share} за интервал']
    return [first, '\n'.join(lines)]


def count_from_text(text):
    matches = re.findall(r'(?<!\d)(\d[\d\s\u00a0\u2009\u202f]*)\s*посетил(?:и|а)?\b', text)
    if not matches:
        raise ValueError('Guide visitor count missing')
    return int(re.sub(r'\s', '', matches[0]))


def tour_count_from_text(text):
    match = re.search(r'\d+\s*отзыв(?:ов|а)?[,\s]*(\d[\d\s]*)\s*(?:заказали|посетил(?:и|а)?)\b', text)
    if not match:
        raise ValueError('Excursion-specific visitor count missing')
    return int(re.sub(r'\s', '', match.group(1)))


def collect_live():
    from playwright.sync_api import sync_playwright
    from monitor import collect
    evidence = {'tours': {}, 'guides': {}}
    counts, guides = {}, {}
    resolved = {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(locale='ru-RU', service_workers='block',
            extra_http_headers={'Cache-Control': 'no-cache', 'Pragma': 'no-cache'})
        page = context.new_page()
        for tour in CONFIG['tours']:
            result = collect(page, dict(tour, name=tour['name']))
            if result['status'] != 'ok':
                # A rendered public counter is still usable when its normal API response
                # was not observed. Match the reviews/visitor header, never the guide total.
                page.locator('h1').wait_for(state='visible', timeout=15000)
                value = tour_count_from_text(page.locator('body').inner_text())
                result.update(visitors=value, status='ok', source=page.url, source_field='rendered excursion header')
            counts[str(tour['id'])] = result['visitors']
            evidence['tours'][str(tour['id'])] = result
            # Resolve the organizer's stable profile, not recommended other guides.
            for g in CONFIG['guides']:
                if g['tour'] != tour['id'] or g['id'] is not None:
                    continue
                label = {'Мадина': 'Мадина', 'Фил': 'Фил', 'Алибек': 'Алибек'}[g['name']]
                links = page.get_by_role('link', name=label, exact=True)
                links.first.wait_for(state='visible', timeout=20000)
                hrefs = {a.get_attribute('href') for a in links.all()}
                urls = {re.search(r'/guide/(\d+)/', h).group(1) for h in hrefs if h and re.search(r'/guide/(\d+)/', h)}
                if len(urls) != 1:
                    raise ValueError('Organizer profile ambiguous: ' + label)
                resolved[label] = int(urls.pop())
            print('Read tour', tour['id'], result['visitors'], flush=True)
        # Alibek is not in the excursion sample; resolve from his established tour.
        for g in CONFIG['guides']:
            gid = g['id'] or resolved.get(g['name'])
            if gid is None:
                page.goto(f"https://experience.tripster.ru/experience/{g['tour']}/", wait_until='networkidle')
                hrefs = {a.get_attribute('href') for a in page.get_by_role('link', name=g['name'], exact=True).all()}
                gids = {int(re.search(r'/guide/(\d+)/', h).group(1)) for h in hrefs if h and re.search(r'/guide/(\d+)/', h)}
                if len(gids) != 1:
                    raise ValueError('Missing unique guide: ' + g['name'])
                gid = gids.pop()
            print('Reading guide profile', g['name'], gid, flush=True)
            url = f'https://experience.tripster.ru/guide/{gid}/'
            page.goto(url, wait_until='networkidle', timeout=45000)
            page.get_by_role('heading', level=1).wait_for(timeout=15000)
            badge = page.get_by_text(re.compile(r'\d[\d\s]*посетил')).first
            badge.wait_for(state='visible', timeout=20000)
            count = count_from_text(badge.inner_text())
            guides[g['name']] = count
            evidence['guides'][g['name']] = {'id': gid, 'url': url, 'visitors': count,
                'checked_at': datetime.now(TZ).isoformat()}
            if g['name'] == 'Асем' and counts['117366'] == 0:
                # Only use the agreed exception while her profile still lists one tour.
                links = page.locator('a[href*="/experience/"]').all()
                tour_ids = {int(m.group(1)) for a in links
                    if (m := re.search(r'/experience/(\d+)/', a.get_attribute('href') or ''))}
                if tour_ids != {117366}:
                    raise ValueError('Asem no longer has exactly one excursion')
                counts['117366'] = count
                evidence['tours']['117366']['override'] = {'reason': 'single-excursion Asem profile', 'source': url}
            print('Read guide', g['name'], count, flush=True)
        browser.close()
    return {'date': datetime.now(TZ).date().isoformat(), 'checked_at': datetime.now(TZ).isoformat(),
            'tours': counts, 'guides': guides, 'evidence': evidence}


def due(now, completed):
    return completed is None and ((now.day == 1 and now.hour >= 12) or (now.day == 2 and now.hour < 12))


def run(mode=None):
    now = datetime.now(TZ); month = now.strftime('%Y-%m')
    store = GitHubStore()
    if mode == 'test':
        current, previous = snapshot('current'), snapshot('old')
        key = '2026-12-03-test'
    elif mode == 'check':
        current = collect_live()
        path = 'data/monthly/validation/' + os.environ['GITHUB_RUN_ID'] + '.json'
        store.write(path, current)
        print('Live collection validated; no Telegram delivery and no baseline change.')
        return
    else:
        completed, _ = store.read(f'data/monthly/completed/{month}.json')
        if not due(now, completed):
            print('Task 8 not due or already complete.'); return
        key = month
        pending, _ = store.read(f'data/monthly/pending/{key}.json')
        previous, _ = store.read('data/monthly/latest.json')
        if previous is None:
            raise ValueError('Previous successful baseline missing')
        if pending:
            current, previous = pending['current'], pending['previous']
        else:
            current = collect_live()
            store.write(f'data/monthly/pending/{key}.json', {'current': current, 'previous': previous})
    payload = {'id': key, 'messages': reports(current, previous)}
    path = f'data/monthly/deliveries/{key}.json'
    receipt = deliver(payload, lambda: store.read(path),
                      lambda value, sha: store.write(path, value, sha), send)
    store.write(f'data/monthly/measurements/{key}.json', {'current': current, 'previous_date': previous['date'],
                                                            'reports': payload['messages']}) if store.read(f'data/monthly/measurements/{key}.json')[0] is None else None
    if mode != 'test':
        _, sha = store.read('data/monthly/latest.json')
        store.write('data/monthly/latest.json', current, sha)
        completed = {'ok': True, 'month': month, 'completed_at': datetime.now(TZ).isoformat(),
                     'delivery_complete': True, 'reports': len(receipt['messages'])}
        store.write(f'data/monthly/completed/{month}.json', completed)
    print('Task 8: both reports confirmed by Telegram; receipts saved.')


def send(text):
    return request_json('https://api.telegram.org/bot' + os.environ['TELEGRAM_BOT_TOKEN'] + '/sendMessage',
                        {'chat_id': os.environ['TELEGRAM_CHAT_ID'], 'text': text,
                         'link_preview_options': {'is_disabled': True}}, {'Content-Type': 'application/json'})


if __name__ == '__main__':
    try:
        run(os.environ.get('MONTHLY_MODE') or None)
    except Exception as exc:
        # URLs in network exceptions may contain bot tokens; log only the type.
        print('Task 8 incomplete:', type(exc).__name__, str(exc) if isinstance(exc, (ValueError, RuntimeError)) else '', flush=True)
        sys.exit(1)
