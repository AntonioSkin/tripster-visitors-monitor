// No Cloudflare dependency: the same decisions run in the Worker and in tests.
export const OWNER = 'AntonioSkin';
export const REPOS = ['tripster-visitors-monitor', 'tripster-price-monitor'];
export const MAX_DAILY_ATTEMPTS = 256;
export const TOURS = [51192, 96862, 53900, 57434, 85543, 55575, 54971];
export const PRICE_TOURS = [51192,57434,96862,51584,85543,83542,102873,62177,58617,53900,58568,
  70193,51600,53155,54971,55575,54209,52987,75208,117523,120781,117366,118832,109950,
  59591,30319,122651,127581,109984,107412,128352,107490,130393,
  135603,130498,137697,133922,137139,133633,132086,136921,54102,136925,136931,138507];
export const TASKS = [
  ['1', 'daily.yml', 'Посетители'], ['2', 'seats.yml', 'Места 0–6'],
  ['3', 'calendar-history.yml', 'Юлия и Дмитрий'], ['4', 'fx.yml', 'Курс Wise'],
  ['5', 'closures.yml', 'Закрытие мест'], ['6', 'tickets.yml', 'Новые билеты'],
  ['7', 'monitor.yml', 'Цены'],
].map(([id, workflow, title]) => ({id, workflow, title,
  repo: id === '7' ? REPOS[1] : REPOS[0]}));
const MONTHLY_TASK = {id:'8', workflow:'monthly-reports.yml', title:'Месячный отчёт', repo:REPOS[0]};
const MINUTE = 60_000;
const OFFSET = 5 * 60 * MINUTE;
const activeStatuses = ['queued', 'in_progress', 'waiting', 'pending', 'requested'];

export class SafeError extends Error {}
export function localDate(now) { return new Date(+now + OFFSET).toISOString().slice(0, 10); }
function hour(now) { return new Date(+now + OFFSET).getUTCHours(); }
function at(day, h) { return Date.parse(`${day}T${String(h).padStart(2, '0')}:00:00+05:00`); }
function stamp(value, now) {
  // Naive timestamps must never silently inherit a runtime timezone.
  if (typeof value !== 'string' || !/(Z|[+-]\d\d:\d\d)$/.test(value)) return null;
  const n = Date.parse(value);
  return Number.isFinite(n) && n <= +now + MINUTE ? n : null;
}
function setMatches(values, expected) {
  return Array.isArray(values) && values.length === expected.length &&
    new Set(values).size === expected.length && expected.every(x => values.includes(x));
}
function latestSlot(now, hours) {
  const day = localDate(now);
  const h = hours.filter(h => at(day, h) <= +now).at(-1);
  const d = h === undefined ? localDate(new Date(+now - 86400000)) : day;
  const chosen = h === undefined ? hours.at(-1) : h;
  return {day: d, hour: chosen, start: at(d, chosen), key: `${d}T${String(chosen).padStart(2, '0')}:00`};
}

export function evidenceSpec(task, now) {
  const day = localDate(now);
  if (task.id === '8') {
    const key = day.slice(0, 7);
    const start = at(key + '-01', 12);
    const end = at(key + '-02', 12);
    return {key, start, end, deadline:end, delay:45 * MINUTE,
      files:[`data/monthly/completed/${key}.json`, `data/monthly/deliveries/${key}.json`]};
  }
  if (task.id === '1') return {key: day, start: at(day, 8), delay: 45 * MINUTE, deadline:at(day, 13),
    files: [`data/daily/${day}.json`, `data/telegram/${day}.json`, 'excursions.json']};
  if (task.id === '2') return {key: 'rolling', delay: 30 * MINUTE,
    files: ['', '/51691', '/83542', '/103689'].map(s => `data/seats${s}/status.json`)};
  if (task.id === '3' || task.id === '4') {
    const slot = latestSlot(now, task.id === '3' ? [8, 11, 14, 17, 20, 23] : [11, 20]);
    // Calendar collection has a two-hour window. The currency script accepts
    // its 11:00 slot until 20:00 and its 20:00 slot until local midnight.
    const windowMinutes = task.id === '3' ? 120 : slot.hour === 11 ? 540 : 240;
    return {...slot, delay: 45 * MINUTE, deadline:slot.start + 120 * MINUTE,
      end: slot.start + windowMinutes * MINUTE,
      files: [task.id === '3' ? `data/calendar_history/joint/telegram/${slot.key}.json`
        : `data/fx/completed/${slot.key}.json`]};
  }
  if (task.id === '5') return {key: 'rolling', delay: 30 * MINUTE,
    files: ['data/closures/completed.json', 'data/closures/status.json']};
  if (task.id === '6') return {key: 'rolling', delay: 20 * MINUTE,
    files: ['data/tickets/completed.json']};
  return {key: 'rolling', delay: 15 * MINUTE,
    files: ['data/watchdog/completed.json','data/watchdog/status.json']};
}

function completeVisitorSnapshot(snapshot, tours) {
  const rows = snapshot?.results;
  if (!Array.isArray(tours) || !tours.length || !Array.isArray(rows)) return false;
  const required = new Set(tours.map(tour => tour.id));
  const ids = rows.map(row => row?.id);
  const observed = new Set(ids);
  if (observed.size !== rows.length || ![...required].every(id => observed.has(id))) return false;
  if (!rows.every(row => Number.isInteger(row?.id) && row.id > 0 &&
      row.status === 'ok' && Number.isInteger(row.visitors) && row.visitors >= 0)) return false;
  if (Object.hasOwn(snapshot, 'expected_ids')) {
    return setMatches(snapshot.expected_ids, ids);
  }
  return rows.every(row => required.has(row.id) || ['Юлия', 'Дмитрий'].includes(row.guide));
}

export function assess(task, spec, docs, latest, now) {
  let ok = false, last = null, priceSafe = false;
  if (task.id === '1') {
    const [snapshot, receipt, tours] = docs;
    last = stamp(receipt?.sent_at, now);
    ok = snapshot?.date === spec.key && completeVisitorSnapshot(snapshot, tours) &&
      last >= spec.start && last !== null && typeof receipt?.snapshot === 'string' &&
      /^data\/runs\/\d{8}T\d+\.json$/.test(receipt.snapshot);
  } else if (task.id === '2') {
    const stamps = docs.map(d => stamp(d?.checked_at, now));
    last = stamps.every(n => n !== null) ? Math.min(...stamps) : null;
    ok = docs.every(d => d?.ok === true) && last !== null && +now - last < spec.delay;
  } else if (task.id === '3') {
    const receipt = docs[0];
    const silent = receipt?.notification === 'suppressed_no_changes' &&
      receipt.changes_detected === false && receipt.delivery_required === false &&
      receipt.delivery_complete === true && !receipt.sent_at;
    const delivered = receipt?.notification === undefined ||
      (receipt.notification === 'sent' && receipt.changes_detected === true &&
        receipt.delivery_required === true && receipt.delivery_complete === true);
    last = stamp(silent ? receipt.completed_at : delivered ? receipt?.sent_at : null, now);
    ok = docs[0]?.observation_id === spec.key && setMatches(docs[0]?.tours, TOURS) &&
      last !== null && last >= spec.start && last <= spec.end;
  } else if (task.id === '4') {
    last = stamp(docs[0]?.completed_at, now);
    ok = last !== null && last >= spec.start && last <= spec.end &&
      Number(docs[0]?.rate) > 0 && stamp(docs[0]?.checked_at, now) >= spec.start;
  } else if (task.id === '5') {
    last = stamp(docs[0]?.completed_at, now);
    ok = docs.every(d => d?.ok === true) && setMatches(docs[0]?.tours, TOURS) &&
      last !== null && +now - last < spec.delay;
  } else if (task.id === '6') {
    last = stamp(docs[0]?.completed_at, now);
    ok = docs[0]?.ok === true && last !== null && last <= +now && +now - last < spec.delay &&
      Number.isInteger(docs[0]?.tickets_count) && docs[0].tickets_count >= 0;
  } else if (task.id === '8') {
    const receipt = docs[0];
    last = stamp(receipt?.completed_at, now);
    ok = receipt?.ok === true && receipt.month === spec.key && receipt.delivery_complete === true &&
      receipt.reports === 2 && last !== null && last >= spec.start && last <= spec.end;
  } else {
    priceSafe = docs[1]?.recovery_safe === true && stamp(docs[1]?.checked_at, now) !== null;
    last = stamp(docs[0]?.completed_at, now);
    ok = priceSafe && docs[1]?.ok === true && docs[0]?.ok === true &&
      docs[0]?.all_prices_checked === true && docs[0]?.recovery_safe === true &&
      setMatches(docs[0]?.checked_ids, PRICE_TOURS) &&
      docs[0]?.delivery_complete === true && last !== null && +now - last < spec.delay;
  }
  const tooEarly = spec.start !== undefined && +now < spec.start + spec.delay;
  const windowClosed = spec.end !== undefined && +now >= spec.end;
  const running = latest && latest.status !== 'completed';
  const monthlyHold = task.id === '8' && docs[1] != null &&
    (!Array.isArray(docs[1].messages) || docs[1].messages.some(message => message?.status !== 'sent'));
  let status = ok ? 'healthy' : tooEarly ? 'waiting' : running ? 'running' : 'stale';
  if (task.id === '7' && !priceSafe) status = docs[1] ? 'held' : 'unverified';
  return {id: task.id, title: task.title, status, key: spec.key,
    lastSuccess: last === null ? null : new Date(last).toISOString(),
    execution: latest ? {id: latest.id, status: latest.status, conclusion: latest.conclusion,
      updatedAt: latest.updated_at} : null,
    eligible: !monthlyHold && !ok && !tooEarly && !running && !windowClosed && (task.id !== '7' || priceSafe),
    reason: monthlyHold && !ok ? 'monthly_delivery_uncertain' : task.id === '7' && !priceSafe ? 'price_delivery_or_persistence_not_verified'
      : windowClosed && !ok ? 'observation_window_closed' : status};
}

export class GitHubClient {
  // workerd requires the global receiver for native fetch. Calling a stored bare
  // fetch as this.fetcher(...) fails before I/O, although Node tests accept it.
  constructor(token, fetcher = (input, init) => globalThis.fetch(input, init)) {
    this.token = token; this.fetcher = fetcher; this.calls = 0;
  }
  async request(repo, path, {body, missing = false} = {}) {
    if (!REPOS.includes(repo) || !path.startsWith('/') || path.includes('://')) throw new SafeError('outside_allowlist');
    if (++this.calls > 48) throw new SafeError('request_budget_exhausted');
    const headers = {'Accept': 'application/vnd.github+json', 'User-Agent': 'tripster-external-watchdog',
      'X-GitHub-Api-Version': '2022-11-28'};
    if (this.token) headers.Authorization = `Bearer ${this.token}`;
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    let response;
    try {
      response = await this.fetcher(`https://api.github.com/repos/${OWNER}/${repo}${path}`, {
        // Workers supports manual/follow only. Never forward the credential to
        // a redirect destination; the non-2xx check below rejects every 3xx.
        method: body === undefined ? 'GET' : 'POST', headers, redirect: 'manual',
        signal: AbortSignal.timeout(12_000), ...(body === undefined ? {} : {body: JSON.stringify(body)})});
    } catch { throw new SafeError(body === undefined ? 'github_read_unavailable' : 'mutation_result_unknown'); }
    if (missing && response.status === 404) return null;
    if (!response.ok) throw new SafeError(`github_http_${response.status}`);
    // Actions rerun returns 201 with no JSON; dispatch returns 204. HTTP
    // acceptance is recorded separately from later persisted recovery evidence.
    if (response.status === 204 || (body !== undefined && response.status === 201)) return null;
    try { return await response.json(); } catch { throw new SafeError('github_invalid_json'); }
  }
  async head(repo) {
    const d = await this.request(repo, '/git/ref/heads/main');
    if (!/^[a-f0-9]{40}$/.test(d?.object?.sha)) throw new SafeError('invalid_head');
    return d.object.sha;
  }
  async file(repo, path, ref, json = true) {
    const d = await this.request(repo, `/contents/${path.split('/').map(encodeURIComponent).join('/')}?ref=${ref}`, {missing:true});
    if (d === null) return null;
    if (d.encoding !== 'base64' || typeof d.content !== 'string') throw new SafeError('invalid_file');
    try {
      const bytes = Uint8Array.from(atob(d.content.replace(/\s/g, '')), c => c.charCodeAt(0));
      const value = new TextDecoder().decode(bytes);
      return json ? JSON.parse(value) : value;
    } catch { throw new SafeError('invalid_file_encoding'); }
  }
  async latest(task) {
    const d = await this.request(task.repo, `/actions/workflows/${task.workflow}/runs?branch=main&per_page=1`);
    if (!Array.isArray(d.workflow_runs)) throw new SafeError('invalid_runs');
    const run = d.workflow_runs[0] ?? null;
    if (run && (run.head_branch !== 'main' || run.path !== `.github/workflows/${task.workflow}`)) throw new SafeError('unexpected_workflow');
    return run;
  }
  async hasActive(task, evidence = null) {
    for (const status of activeStatuses) {
      const d = await this.request(task.repo, `/actions/runs?branch=main&status=${status}&per_page=100`);
      // Never interpret a partial list as proof of absence.
      if (!Array.isArray(d.workflow_runs) || d.total_count > d.workflow_runs.length) throw new SafeError('active_run_list_incomplete');
      for (const run of d.workflow_runs.filter(r => r.path === `.github/workflows/${task.workflow}` && r.status !== 'completed')) {
        // An older queued run can be superseded by a verified later successful receipt.
        // Never ignore running jobs, newer queues, or an ambiguous send.
        const created = Date.parse(run.created_at);
        const success = Date.parse(evidence?.lastSuccess);
        if (task.id === '6' && status === 'queued' && run.status === 'queued' &&
            evidence?.ticketReceiptValid === true && evidence?.latest?.status === 'completed' && evidence.latest.conclusion === 'success' &&
            Number.isFinite(created) && Number.isFinite(success) && created < success &&
            Date.parse(evidence.latest.created_at) > created) {
          const jobs = await this.jobs(task, run);
          if (jobs.every(j => j.status === 'queued' && !j.started_at)) continue;
        }
        return true;
      }
    }
    return false;
  }
  async jobs(task, run) {
    const d = await this.request(task.repo, `/actions/runs/${run.id}/jobs?filter=latest&per_page=100`);
    if (!Array.isArray(d.jobs) || d.total_count > d.jobs.length) throw new SafeError('job_list_incomplete');
    return d.jobs;
  }
  async artifacts(task, run) {
    const d = await this.request(task.repo, `/actions/runs/${run.id}/artifacts?per_page=100`);
    if (!Array.isArray(d.artifacts) || d.total_count > d.artifacts.length) throw new SafeError('artifact_list_incomplete');
    return d.artifacts;
  }
  async commandEvidence(task, pending) {
    if (pending.type === 'rerun_save' && Number.isSafeInteger(pending.runId)) {
      const run = await this.request(task.repo, `/actions/runs/${pending.runId}`);
      if (run?.id !== pending.runId || run.head_branch !== 'main' ||
          run.path !== `.github/workflows/${task.workflow}`) throw new SafeError('unexpected_workflow');
      return Number.isSafeInteger(run.run_attempt) && run.run_attempt > pending.runAttempt ? run.id : null;
    }
    if (pending.type !== 'dispatch' || !/^wd-[1-8]-[a-z0-9]+-[0-9]+$/.test(pending.requestId ?? '') ||
        !Number.isFinite(pending.sentAt)) return null;
    const since = encodeURIComponent(`>=${new Date(pending.sentAt - MINUTE).toISOString()}`);
    const data = await this.request(task.repo,
      `/actions/workflows/${task.workflow}/runs?branch=main&event=workflow_dispatch&created=${since}&per_page=100`);
    if (!Array.isArray(data?.workflow_runs) || !Number.isSafeInteger(data.total_count) ||
        data.total_count !== data.workflow_runs.length) throw new SafeError('command_run_list_incomplete');
    const match = data.workflow_runs.find(run => run.head_branch === 'main' &&
      run.path === `.github/workflows/${task.workflow}` && run.event === 'workflow_dispatch' &&
      run.display_title === `tripster-recovery:${pending.requestId}` &&
      Date.parse(run.created_at) >= pending.sentAt - MINUTE);
    return Number.isSafeInteger(match?.id) ? match.id : null;
  }
  async mutate(task, action) {
    if (![...TASKS, MONTHLY_TASK].some(t => t.id === task.id && t.repo === task.repo && t.workflow === task.workflow)) {
      throw new SafeError('mutation_task_not_allowed');
    }
    if (action.type === 'dispatch') {
      if (action.requestId !== undefined && !/^wd-[1-8]-[a-z0-9]+-[0-9]+$/.test(action.requestId)) {
        throw new SafeError('invalid_request_id');
      }
      return this.request(task.repo, `/actions/workflows/${task.workflow}/dispatches`, {
        body:{ref:'main', ...(action.requestId ? {inputs:{watchdog_request_id:action.requestId}} : {})}});
    }
    if (action.type === 'rerun_save' && Number.isSafeInteger(action.jobId) && action.jobId > 0) {
      return this.request(task.repo, `/actions/jobs/${action.jobId}/rerun`, {body:{}});
    }
    throw new SafeError('mutation_not_allowed');
  }
}

export async function readTask(client, task, now, ref) {
  const spec = evidenceSpec(task, now);
  const latest = await client.latest(task);
  const docs = [];
  for (const path of spec.files) docs.push(await client.file(task.repo, path, ref));
  const closureFailure = task.id === '5' && docs[1]?.ok === false &&
    docs[1].safe_network_timeout === true && docs[1].run_id === String(latest?.id) &&
    docs[1].run_attempt === String(latest?.run_attempt ?? 1) && latest?.conclusion === 'failure';
  const seatsComplete = task.id === '2' && docs.length === 4 && docs.every(d =>
    d?.ok === true && stamp(d.checked_at, now) !== null);
  const ticketReceiptValid = task.id === '6' && docs[0]?.ok === true &&
    Number.isInteger(docs[0]?.tickets_count) && docs[0].tickets_count >= 0 &&
    stamp(docs[0]?.completed_at, now) !== null && Date.parse(docs[0].completed_at) <= +now;
  const pricePartialSafe = task.id === '7' && docs[1]?.ok === false &&
    docs[1].all_prices_checked === false && Array.isArray(docs[1].failed_ids) &&
    docs[1].failed_ids.length > 0 && stamp(docs[1].checked_at, now) !== null;
  const priceDeliveryComplete = task.id === '7' && docs.every(d =>
    d?.recovery_safe === true && d.delivery_complete === true) &&
    Array.isArray(docs[1]?.uncertain_ids) && docs[1].uncertain_ids.length === 0;
  return {...assess(task, spec, docs, latest, now), task, spec, latest, ref, closureFailure,
    seatsComplete, ticketReceiptValid, priceDeliveryComplete, pricePartialSafe, priceCheckedAt: docs[1]?.checked_at};
}

function workflowSafe(source, task) {
  return typeof source === 'string' && /^\s*workflow_dispatch:/m.test(source) &&
    new RegExp(`^  group: tripster-task-${task.id}\\s*$`, 'm').test(source) &&
    /^  cancel-in-progress: false\s*$/m.test(source) && /^  queue: max\s*$/m.test(source) &&
    /^concurrency:\s*$/m.test(source);
}

export function priceLedgerSafe(ledger) {
  const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
  return object(ledger) && ['prices','sent_notifications','pending'].every(key => object(ledger[key])) &&
    Object.keys(ledger.pending).length === 0 && PRICE_TOURS.every(id =>
      Number.isFinite(ledger.prices[id]?.value) && ledger.prices[id].value > 0 && ledger.prices[id].currency === 'RUB');
}

function supportsRequestId(source) {
  return /^      watchdog_request_id:\s*$/m.test(source) &&
    /^run-name:.*format\('tripster-recovery:\{0\}', inputs\.watchdog_request_id\)/m.test(source);
}

export function restoreAction(latest, jobs = [], artifacts = [], taskId,
  {safePriceLedger = false, splitTicketDelivery = false} = {}) {
  if (!latest || latest.status !== 'completed') return {type:'hold', reason:'no_completed_run'};
  if (latest.conclusion === 'success') return {type:'dispatch'};
  const saves = jobs.filter(j => /^save(?: \/ save)?$/.test(j.name));
  const collect = jobs.filter(j => ['collect', 'seats', 'history', 'closures'].includes(j.name));
  const failedSaves = saves.filter(j => j.conclusion === 'failure');
  // Repair only the immutable saved artifact, never resend an already successful collection.
  if (collect.length === 1 && collect[0].conclusion === 'success' && failedSaves.length === 1 &&
      jobs.every(j => j.conclusion === 'success' || j.id === failedSaves[0].id) &&
      taskId && artifacts.some(a => !a.expired &&
        new RegExp(`^monitor-task-${taskId}-${latest.id}-[1-9][0-9]*$`).test(a.name))) {
    return {type:'rerun_save', jobId:failedSaves[0].id};
  }
  // A failed collector can have partially sent alerts. Require its writer to have saved deduplication state.
  if (saves.length === 1 && saves[0].conclusion === 'success') return {type:'dispatch'};
  // The split ticket workflow proves this attempt stopped before its only send step.
  if (taskId === '6' && splitTicketDelivery && latest.conclusion === 'failure' &&
      collect.length === 1 && collect[0].conclusion === 'failure' &&
      saves.length === 1 && saves[0].conclusion === 'skipped') {
    const steps = collect[0].steps ?? [];
    const collection = steps.filter(step => step.name === 'Collect tickets without sending notifications');
    const delivery = steps.filter(step => step.name === 'Send ticket notifications and prepare receipt');
    if (collection.length === 1 && collection[0].conclusion === 'failure' &&
        delivery.length === 1 && delivery[0].conclusion === 'skipped') return {type:'dispatch'};
  }
  // Task 7 reserves every Telegram send in the canonical ledger BEFORE the POST.
  // A lost bundle cannot erase that ledger. Never generalize this exception to tasks 1–6.
  if (taskId === '7' && safePriceLedger && collect.length === 1 && saves.length === 1 &&
      ['failure','cancelled','skipped'].includes(saves[0].conclusion) &&
      collect[0].steps?.some(step => step.name === 'Check all prices and preserve delivery reservations')) {
    return {type:'dispatch'};
  }
  return {type:'hold', reason:'delivery_or_persistence_uncertain'};
}

function incidentFor(result, state) {
  const key = `${result.key}:${result.lastSuccess ?? 'missing'}`;
  const previous = state.perTask[result.id];
  if (previous?.ambiguous && previous.pendingMutation) return previous;
  return previous?.key === key ? previous : {key, attempts:0};
}

function recoveryBlock(client, incident, state, now, thirdReady = false, priceThird = false) {
  if (!client.token) return 'github_token_required';
  if (incident.ambiguous) return 'previous_mutation_result_unknown';
  if (incident.attempts >= (thirdReady ? 3 : 2) || state.daily.count >= MAX_DAILY_ATTEMPTS) return 'attempt_limit';
  if (incident.lastAttempt && +now - incident.lastAttempt < (priceThird ? 20 : incident.attempts === 2 ? 90 : 45) * MINUTE) return 'cooldown';
  return null;
}

function closureTimeoutMatches(result, incident) {
  return result.closureFailure && typeof incident.closureRequestId === 'string' &&
    result.latest.display_title === `tripster-recovery:${incident.closureRequestId}`;
}

function priceThirdReady(result, incident, now) {
  const ended = Date.parse(result.latest?.updated_at);
  return result.id === '7' && incident.attempts === 2 && result.priceDeliveryComplete &&
    result.latest?.status === 'completed' && (result.latest.conclusion === 'cancelled' ||
      (result.latest.conclusion === 'failure' && result.pricePartialSafe &&
        Date.parse(result.priceCheckedAt) >= incident.lastAttempt && Date.parse(result.priceCheckedAt) <= ended)) &&
    typeof incident.priceRequestId === 'string' &&
    result.latest.display_title === `tripster-recovery:${incident.priceRequestId}` &&
    Number.isFinite(ended) && ended >= incident.lastAttempt && ended <= +now;
}

function queueBlock(result, state, client, now, closureThirdRetry) {
  const incident = incidentFor(result, state);
  const thirdReady = closureThirdRetry && result.id === '5' &&
    incident.firstClosureTimeout === true && closureTimeoutMatches(result, incident);
  const priceThird = priceThirdReady(result, incident, now);
  const hold = recoveryBlock(client, incident, state, now, thirdReady || priceThird, priceThird);
  if (!hold && priceThird) return +now - Date.parse(result.latest.updated_at) < 20 * MINUTE ? 'cooldown' : null;
  if (hold || !thirdReady || incident.attempts !== 2) return hold;
  const ended = Date.parse(result.latest.updated_at);
  if (!Number.isFinite(ended) || ended > +now) return 'closure_timeout_not_verified';
  return +now - ended < 90 * MINUTE ? 'cooldown' : null;
}

function prioritySignature(result) {
  return JSON.stringify([result.key, result.lastSuccess, result.latest?.id, result.latest?.updated_at]);
}

function chooseCandidate(ordered, state, client, now, allow) {
  const candidates = ordered.filter(r => r.eligible && allow.includes(r.id));
  const ready = candidates.filter(r => !recoveryBlock(client, incidentFor(r, state), state, now));
  // Expired soft deadlines cannot displace an observation still inside its window.
  // A held preflight loses priority for this evidence/run, but stays in the fair queue.
  const urgent = ready.filter(r => r.spec.deadline > +now &&
    state.priorityHolds[r.id] !== prioritySignature(r));
  urgent.sort((a, b) => a.spec.deadline - b.spec.deadline ||
    Number(b.spec.end === b.spec.deadline) - Number(a.spec.end === a.spec.deadline));
  return urgent[0] ?? ready[0] ?? candidates[0];
}

function queueOrder(ordered, state, client, now, allow, closureThirdRetry) {
  const eligible = ordered.filter(result => result.eligible && allow.includes(result.id));
  const reason = result => queueBlock(result, state, client, now, closureThirdRetry);
  const ready = eligible.filter(result => !reason(result));
  const rank = result => {
    if (state.priorityHolds[result.id] === prioritySignature(result)) return 3;
    if (result.id === '3' && result.spec.deadline > +now) return 0;
    if (result.spec.deadline > +now) return 1;
    return 2;
  };
  ready.sort((a, b) => rank(a) - rank(b) ||
    (rank(a) === 1 ? a.spec.deadline - b.spec.deadline :
      (state.waitingSince[a.id] ?? +now) - (state.waitingSince[b.id] ?? +now)));
  return [...ready, ...eligible.filter(result => reason(result))];
}

export async function cycle({client, storage, now = new Date(), mode = 'observe', allow = [],
  reconcile = false, queueV2 = false, closureThirdRetry = false}) {
  if (!['observe', 'recover'].includes(mode)) throw new SafeError('invalid_mode');
  const state = await storage.get('state') ?? {perTask:{}, history:[], daily:{}};
  state.priorityHolds ??= {};
  if (state.daily.day !== localDate(now)) state.daily = {day:localDate(now), count:0};
  const refs = {};
  const results = [];
  const monthly = evidenceSpec(MONTHLY_TASK, now);
  const tasks = allow.includes('8') && +now >= monthly.start + monthly.delay && +now < monthly.end
    ? [...TASKS, MONTHLY_TASK] : TASKS;
  for (const task of tasks) {
    try {
      refs[task.repo] ??= await client.head(task.repo);
      const result = await readTask(client, task, now, refs[task.repo]);
      results.push(result);
      const pending = state.perTask[task.id]?.pendingMutation;
      const seatsReconciled = result.seatsComplete && state.perTask[task.id]?.ambiguous &&
        Number.isFinite(pending?.sentAt) && Date.parse(result.lastSuccess) > pending.sentAt &&
        Date.parse(result.lastSuccess) <= +now;
      if (result.status === 'healthy' || seatsReconciled) {
        delete state.perTask[task.id];
        delete state.priorityHolds[task.id];
      }
    } catch (e) {
      results.push({id:task.id, title:task.title, status:'unknown', eligible:false,
        reason:e instanceof SafeError ? e.message : 'read_failed'});
    }
  }
  let reconciliation = null, reconciliationFailed = false;
  if (reconcile && mode === 'recover' && !results.some(r => r.status === 'unknown')) {
    // One bounded read-only reconciliation per cycle. Absence is NEVER proof of rejection.
    const cursor = state.reconcileCursor ?? 0;
    const pending = [...results.slice(cursor), ...results.slice(0,cursor)].find(r => allow.includes(r.id) && state.perTask[r.id]?.ambiguous &&
      state.perTask[r.id].pendingMutation && +now - state.perTask[r.id].lastAttempt >= 5 * MINUTE);
    if (pending) {
      state.reconcileCursor = (results.indexOf(pending) + 1) % tasks.length;
      try {
        const incident = state.perTask[pending.id];
        const runId = await client.commandEvidence(pending.task, incident.pendingMutation);
        reconciliation = {task:pending.id, outcome:runId ? 'command_seen' : 'command_not_visible'};
        if (runId) {
          incident.ambiguous = false;
          delete incident.pendingMutation;
          // Preserve attempts, lastAttempt and daily count, including the normal cooldown.
        }
      } catch {
        reconciliationFailed = true;
        reconciliation = {task:pending.id, outcome:'command_read_unavailable'};
      }
    }
  }
  // An unavailable/partial read must never become a reason to restart anything.
  let action = {type:'none', reason:mode === 'observe' ? 'observation_only' : 'no_eligible_task'};
  const cursor = state.cursor ?? 0;
  const ordered = [...results.slice(cursor), ...results.slice(0, cursor)];
  const incomplete = reconciliationFailed || results.some(r => r.status === 'unknown');
  const decisions = {};
  if (queueV2) {
    state.waitingSince ??= {};
    for (const result of results) {
      if (result.status === 'healthy' || result.status === 'waiting' ||
          result.reason === 'observation_window_closed') delete state.waitingSince[result.id];
      else if (result.eligible && allow.includes(result.id)) state.waitingSince[result.id] ??= +now;
      decisions[result.id] = result.eligible && allow.includes(result.id)
        ? incomplete ? 'incomplete_observation' :
          queueBlock(result, state, client, now, closureThirdRetry) ?? 'waiting_in_queue'
        : result.reason;
    }
  }
  const candidates = queueV2 ? queueOrder(ordered, state, client, now, allow, closureThirdRetry) :
    [chooseCandidate(ordered, state, client, now, allow)].filter(Boolean);
  for (const candidate of mode === 'recover' ? candidates : []) {
    state.cursor = (results.indexOf(candidate) + 1) % tasks.length;
    if (incomplete) {
      action = {type:'hold', task:candidate.id, reason:'incomplete_observation'};
      break;
    }
    const task = candidate.task;
    const incident = incidentFor(candidate, state);
    state.perTask[task.id] = incident;
    const blocked = queueBlock(candidate, state, client, now, queueV2 && closureThirdRetry);
    let preflight = false;
    let reserved = false;
    // Include the longest preflight path and reserve one request for the mutation.
    if (queueV2 && !blocked && client.calls + candidate.spec.files.length + 12 > 48) {
      decisions[task.id] = 'request_budget_exhausted';
      continue;
    }
    if (blocked) action = {type:'hold', reason:blocked};
    else try {
      preflight = true;
      // Re-read current main and persisted evidence immediately before deciding.
      const ref = await client.head(task.repo);
      const fresh = await readTask(client, task, now, ref);
      if (!fresh.eligible) action = {type:'hold', reason:'recovered_during_check'};
      else if (await client.hasActive(task, fresh)) action = {type:'hold', reason:'run_already_active'};
      else {
        const workflow = await client.file(task.repo, `.github/workflows/${task.workflow}`, ref, false);
        if (!workflowSafe(workflow, task)) {
          action = {type:'hold', reason:'workflow_lock_not_verified'};
        } else {
          const jobs = task.id === '8' || fresh.latest?.conclusion === 'success' ? [] : await client.jobs(task, fresh.latest);
          const artifacts = jobs.some(j => /^save(?: \/ save)?$/.test(j.name) && j.conclusion === 'failure')
            ? await client.artifacts(task, fresh.latest) : [];
          let safePriceLedger = false;
          if (reconcile && task.id === '7') {
            safePriceLedger = /run: python safe_monitor\.py\s*$/m.test(workflow) &&
              priceLedgerSafe(await client.file(task.repo, 'data/watchdog/runtime.json', ref));
          }
          action = reconcile && task.id === '7' && !safePriceLedger
            ? {type:'hold', reason:'price_delivery_or_persistence_not_verified'}
            : task.id === '8' ? {type:'dispatch'} : restoreAction(fresh.latest, jobs, artifacts, task.id, {safePriceLedger,
              splitTicketDelivery:queueV2 && /run: python -m tickets\.monitor --collect-to /m.test(workflow) &&
                /run: python -m tickets\.monitor --deliver-from /m.test(workflow)});
          if (action.type === 'dispatch' && reconcile && supportsRequestId(workflow)) {
            action = {...action, requestId:`wd-${task.id}-${(+now).toString(36)}-${state.daily.count + 1}`};
          }
          const closureTimeoutSaved = task.id === '5' && closureThirdRetry &&
            closureTimeoutMatches(fresh, incident) && jobs.filter(job => /^save(?: \/ save)?$/.test(job.name)).length === 1 &&
            jobs.some(job => /^save(?: \/ save)?$/.test(job.name) && job.conclusion === 'success');
          const priceThird = reconcile && task.id === '7' && safePriceLedger &&
             priceThirdReady(fresh, incident, now) && +now - Date.parse(fresh.latest.updated_at) >= 20 * MINUTE;
           if (incident.attempts === 2 && (!(closureTimeoutSaved || priceThird) || action.type !== 'dispatch' ||
              !action.requestId || fresh.lastSuccess !== candidate.lastSuccess)) {
            action = {type:'hold', reason:'closure_timeout_not_verified'};
          }
          if (action.type !== 'hold') {
            if (task.id === '5' && closureThirdRetry) {
              if (incident.attempts === 1) incident.firstClosureTimeout = closureTimeoutSaved;
              incident.closureRequestId = action.requestId;
            }
            if (task.id === '7') incident.priceRequestId = action.requestId;
             incident.attempts++;
            incident.lastAttempt = +now;
            incident.ambiguous = true;
            state.daily.count++;
            if (reconcile) incident.pendingMutation = {type:action.type, sentAt:+now,
              ...(action.requestId ? {requestId:action.requestId} : {}),
              runId:fresh.latest?.id, runAttempt:fresh.latest?.run_attempt ?? 1};
            // Reserve BEFORE the external mutation. A crash/timeout cannot immediately replay it.
            await storage.put('state', structuredClone(state));
            reserved = true;
            try {
              await client.mutate(task, action);
              incident.ambiguous = false;
              delete incident.pendingMutation;
              action = {...action, task:task.id, outcome:'accepted_waiting_for_fresh_evidence'};
            } catch {
              action = {type:'hold', task:task.id, reason:'mutation_result_unknown'};
            }
          }
        }
      }
    } catch (e) { action = {type:'hold', reason:e instanceof SafeError ? e.message : 'preflight_failed'}; }
    if (preflight && action.type === 'hold') state.priorityHolds[task.id] = prioritySignature(candidate);
    else if (preflight) delete state.priorityHolds[task.id];
    if (action.type === 'hold') action = {...action, task:task.id};
    if (!queueV2) break;
    decisions[task.id] = action.outcome ?? action.reason;
    if (reserved) {
      delete state.waitingSince[task.id];
      break;
    }
    // Only definite local holds allow further work. A failed read or write leaves
    // the state of the cycle uncertain, so stop here.
    if (!blocked && !['recovered_during_check','run_already_active','workflow_lock_not_verified',
      'no_completed_run','delivery_or_persistence_uncertain','price_delivery_or_persistence_not_verified','closure_timeout_not_verified']
      .includes(action.reason)) break;
  }
  const summary = {checkedAt:now.toISOString(), timezone:'Asia/Almaty', mode,
    ...(queueV2 ? {decisions} : {}),
    ...(reconciliation ? {reconciliation} : {}),
    dailyAttempts:state.daily.count, dailyLimit:MAX_DAILY_ATTEMPTS,
    tasks:results.map(({task, spec, latest, ref, eligible, closureFailure, seatsComplete, priceDeliveryComplete, pricePartialSafe, priceCheckedAt, ...r}) => r), action, githubRequests:client.calls};
  state.history = [...state.history.slice(-99), summary];
  state.last = summary;
  await storage.put('state', state);
  return summary;
}

