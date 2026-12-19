function activeAt(stage, minute) {
    return stage.transfers.filter(t => t.start <= minute && minute < t.end);
}

function clockText(minute) {
    const seconds = Math.floor(minute * 60);
    return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
        .map(n => String(n).padStart(2, '0')).join(':');
}

function flowState(snapshots, name, minute) {
    const stage = snapshots[name], active = activeAt(stage, minute);
    const rates = {};
    for (const t of active) rates[t.route] = (rates[t.route] || 0) + t.power;
    const compare = name === 'Disrupted' || name === 'Rescued';
    const losses = compare ? activeAt(snapshots.Baseline, minute)
        .filter(t => (rates[t.route] || 0) < t.power) : [];
    const prior = name === 'Rescued' ? activeAt(snapshots.Disrupted, minute) : [];
    const gains = name === 'Rescued' ? active.filter(t =>
        !prior.some(p => p.route === t.route && p.power >= t.power)) : [];
    const cause = {source_delay: 'Source delay', connection_outage: 'Connection outage',
        source_volume_reduction: 'Source volume reduced'}[stage.event];
    const notes = losses.map(t => (cause || 'Baseline difference') + ' · ' +
        t.route.split('').join(' → ') + (rates[t.route] ? ' reduced' : ' interrupted'));
    for (const t of gains) notes.push(t.route.split('').join(' → ') +
        (snapshots.Baseline.transfers.some(b => b.route === t.route)
            ? ' · Rescheduled transfer' : ' · New route vs disrupted'));
    return {active, rates, blocked: losses.find(t => !rates[t.route])?.route || '', note: notes.join(' / '),
        signal: losses.length ? 'loss' : gains.length ? 'gain' : ''};
}

function factoryEffects(q) {
    const scene = q('.scene'), note = q('.change'), beacon = q('.beacon');
    const ring = q('.ring');
    const paths = ['.feed-a', '.feed-b', '.to-c', '.to-d', '.ad', '.bc'].map(selector =>
        Array.from(q(selector).querySelectorAll?.('.spark') || []));
    const units = ['A','B'].map(k => ({
        body: q('.unit-' + k), rotor: q('.unit-' + k + ' .rotor'),
        shine: q('.unit-' + k + ' .shine')
    }));
    return (flow, minute, changed) => {
        const {AC = 0, AD = 0, BC = 0, BD = 0} = flow.rates;
        const power = [AC + AD, BC + BD, AC, BD, AD, BC];
        if (changed) {
            scene.dataset.blocked = flow.blocked;
            for (const key of 'ABCD') {
                const machine = q('.machine-' + key);
                const disrupted = flow.blocked.includes(key) ||
                    (flow.signal === 'loss' && flow.rates.BD && 'BD'.includes(key));
                machine.classList.toggle('affected', Boolean(disrupted));
                machine.setAttribute('aria-description', disrupted ? flow.note :
                    flow.active.some(t => t.route.includes(key)) ? 'Transferring' : 'Idle');
            }
            scene.dataset.signal = note.dataset.kind = flow.signal;
            note.textContent = flow.note;
            units.forEach((u,i) => {
                u.body.classList.toggle('on', power[i] > 0);
                if (!power[i]) u.rotor.setAttribute('transform', 'rotate(0)');
            });
        }
        // Layered streaks share a leading edge. Phase is independent of frame count.
        power.forEach((kw,i) => {
            if (!kw) return;
            const phase = minute * 19 * kw / (kw + 35);
            paths[i].forEach((path,j) => path.setAttribute('stroke-dashoffset',
                -(phase % 36 + [0,5,12][j])));
            if (i > 1) return;
            const u = units[i];
            u.rotor.setAttribute('transform', 'rotate(' + (minute * 18 % 360) + ')');
            u.shine.setAttribute('opacity', (.38 + .52 * kw / (kw + 35)) *
                (.92 + .08 * Math.cos(phase * Math.PI / 18)));
        });
        if (flow.signal) {
            const wave = (1 + Math.cos(minute * .48)) / 2;
            beacon.setAttribute('r', 24 + 16 * wave);
            beacon.setAttribute('opacity', .48 - .37 * wave);
            if (flow.blocked) {
                ring.setAttribute('r', 18 + 20 * wave);
                ring.setAttribute('opacity', 1 - .85 * wave);
            }
        }
    };
}

function mountPlayback(root, snapshots) {
    const q = selector => root.querySelector(selector);
    const scenario = q('.scenario'), slider = q('[type=range]');
    const speed = q('.speed'), reduce = q('.reduce');
    const stages = ['Baseline', 'Disrupted', 'Rescued'];
    const saved = root.playback;
    const state = root.playback = saved || {
        name: snapshots.Rescued.case ? 'Rescued' : 'Baseline',
        minute: snapshots.Rescued.case ? snapshots.Rescued.transfers.at(-1)?.start : undefined,
        speed: 5, reduced: root.motionPreference ?? matchMedia('(prefers-reduced-motion: reduce)').matches
    };
    scenario.replaceChildren();
    for (const name of Object.keys(snapshots)) {
        scenario.add(new Option(stages.includes(name) ? 'Scenario ' + (snapshots.Baseline.case || 'A') + ' · ' + name : name, name));
    }
    speed.value = state.speed;
    reduce.checked = state.reduced;
    let frame = null, anchor, origin, stage, events, start, end, previous;
    const listeners = new AbortController();
    const on = (el, type, fn) => el.addEventListener(type, fn, {signal: listeners.signal});

    if (root.querySelectorAll) {
        const box = q('.workspace'), expand = q('.expand');
        const tour = q('.tour'), skip = q('.skip'), guide = q('.guide');
        function fullscreen(open) {
            box.classList.toggle('immersive', open);
            expand.textContent = open ? 'Exit fullscreen' : 'Fullscreen';
            expand.setAttribute('aria-pressed', String(open));
        }
        on(expand, 'click', async () => {
            if (box.classList.contains('immersive')) {
                if (box.matches(':fullscreen')) await document.exitFullscreen();
                fullscreen(false);
            } else {
                fullscreen(true);
                try { await box.requestFullscreen(); } catch { /* CSS fallback */ }
            }
        });
        on(document, 'fullscreenchange', () => fullscreen(box.matches(':fullscreen')));
        on(document, 'keydown', e => {
            if (e.key === 'Escape' && box.classList.contains('immersive')) {
                fullscreen(false);
                expand.focus();
            }
        });

        let index = 0;
        function finish() {
            index = 0;
            tour.textContent = 'Judge walkthrough';
            skip.hidden = true;
            guide.textContent = '';
        }
        finish();
        on(q('[type=range]'), 'input', finish);
        for (const selector of ['.reset','.replay','.next','.prev','.play']) {
            on(q(selector), 'click', finish);
        }
        on(skip, 'click', () => { finish(); tour.focus(); });
        on(scenario, 'change', finish);
        on(tour, 'click', () => {
            if (index === 4) return finish();
            const name = ['Baseline','Disrupted','Rescued','Rescued'][index];
            const baseline = snapshots.Baseline.transfers;
            const target = baseline.find(t => t.route === 'BD') || baseline[0];
            const changed = snapshots.Rescued.transfers.find(t =>
                flowState(snapshots,'Rescued',t.start).signal === 'gain');
            load(name);
            seek((index >= 2 && changed ? changed : target)?.start ?? start);
            const outcome = q('.outcome h2')?.textContent || 'Simulation';
            const unchanged = !snapshots.Disrupted.event;
            guide.textContent = [
                '1 / 4 · Waste heat can replace heating only when compatible windows overlap.',
                '2 / 4 · ' + (q('.change').textContent || 'Compare the unchanged transfer with the baseline.'),
                '3 / 4 · ' + (unchanged ? 'No disruption was applied. No intervention is needed.' : changed ? q('.shift-label').textContent + ' · Check the new allocation.' :
                    'No extra transfer at this window. Review the remaining constraints.'),
                '4 / 4 · ' + outcome + ' · ' + Array.from(root.querySelectorAll('.counters dd'),
                    el => el.dataset.final || el.textContent).join(' · ') + ' · Estimated per intervention.'
            ][index++];
            tour.textContent = index === 4 ? 'Finish' : 'Next step';
            skip.hidden = false;
        });

        // Keep the exact formatted result accessible. Intermediate frames are visual only.
        const counters = root.querySelectorAll('.counters dd');
        let counterFrame;
        function settle() {
            if (counterFrame) cancelAnimationFrame(counterFrame);
            counters.forEach(el => { if (el.dataset.final) el.textContent = el.dataset.final; });
        }
        listeners.signal.addEventListener('abort', settle);
        on(reduce, 'change', settle);
        const signature = JSON.stringify([snapshots, Array.from(counters, el => el.textContent)]);
        if (!state.reduced && root.counterSignature !== signature && counters.length) {
            const begin = performance.now();
            const values = Array.from(counters, el => {
                el.dataset.final = el.textContent;
                el.setAttribute('aria-label', el.textContent);
                return el.textContent.match(/^([^0-9-]*)(-?[0-9,]+(?:[.][0-9]+)?)(.*)$/);
            });
            function count(now) {
                const fraction = Math.max(0,(now - begin) / 650);
                if (fraction >= 1) return settle();
                counters.forEach((el,i) => {
                    const match = values[i];
                    if (!match || /e[+-]/.test(match[3])) return;
                    const value = Number(match[2].replaceAll(',', '')) * (1 - (1-fraction)**3);
                    el.textContent = match[1] + value.toFixed(match[2].split('.')[1]?.length || 0) + match[3];
                });
                counterFrame = requestAnimationFrame(count);
            }
            counterFrame = requestAnimationFrame(count);
        }
        root.counterSignature = signature;
    }

    const paint = factoryEffects(q);
    const marker = q('.shift-track b'), shift = q('.shift');
    let flow, boundary, lastPaint, lastSecond, shiftedWindow;

    function draw() {
        const time = state.minute;
        const second = Math.floor(time * 60);
        if (lastSecond !== second || previous === undefined) {
            lastSecond = second;
            const stamp = clockText(time);
            q('time').textContent = stamp;
            slider.value = Math.floor(time);
            slider.setAttribute('aria-valuetext', stamp);
        }
        const changed = previous === undefined || time >= boundary;
        if (changed) {
            flow = flowState(snapshots, state.name, time);
            boundary = events.find(t => t > time) ?? Infinity;
            const active = flow.active;
            previous = active.map(t => t.route.split('').join(' → ') + ' · ' +
                t.power.toFixed(2) + ' kW').join(' / ') || 'No active transfer';
            q('.activity').textContent = previous;
            const routes = active.map(t => t.route);
            for (const [selector, keys] of Object.entries({
                '.feed-a': ['AC','AD'], '.feed-b': ['BC','BD'],
                '.to-c': ['AC'], '.to-d': ['BD']
            })) q(selector).classList.toggle('active', keys.some(k => routes.includes(k)));
            for (const key of ['AD','BC']) {
                q('.cross').classList.toggle(key, routes.includes(key));
            }
            for (const key of ['A','B','C','D']) {
                q('.machine-' + key).classList.toggle('transferring', routes.some(r => r.includes(key)));
            }
            q('.prev').disabled = time <= start;
            q('.next').disabled = time >= end;
        }
        if (changed || (!state.reduced && time - lastPaint >= state.speed / 30)) {
            paint(flow, state.reduced ? 0 : time, changed);
            lastPaint = time;
            if (marker?.style && !shift.hidden) {
                marker.style.left = (100 * (time - start) / (end - start)) + '%';
                const [a,b] = shiftedWindow;
                const progress = Math.max(0, Math.min(1, (time - a) / (b - a)));
                shift.style.setProperty('--elapsed', state.reduced ? 0 : progress);
            }
        }
    }
    function controls() {
        root.classList.toggle('reduced', state.reduced);
        root.classList.toggle('paused', !state.running || state.reduced);
        q('.play').textContent = state.running ? 'Pause' : 'Play';
        q('.status').textContent = state.running ? 'Playing' : state.minute >= end ? 'Complete' : 'Paused';
        q('.prev').disabled = state.minute <= start;
        q('.next').disabled = state.minute >= end;
    }
    function cancel() {
        if (frame !== null) cancelAnimationFrame(frame);
        frame = null;
    }
    function seek(value, run = false) {
        cancel();
        state.minute = Math.max(start, Math.min(end, value));
        state.running = run && state.minute < end;
        previous = undefined;
        origin = state.minute;
        anchor = performance.now();
        draw();
        controls();
        if (state.running) frame = requestAnimationFrame(tick);
    }
    function tick(now) {
        frame = null;
        if (!state.running || listeners.signal.aborted) return;
        const time = origin + Math.max(0, now - anchor) * state.speed / 1000;
        if (time >= end) return seek(end);
        state.minute = time;
        draw();
        q('.prev').disabled = time <= start;
        frame = requestAnimationFrame(tick);
    }
    function load(name, resume = false, switching = false) {
        scenario.value = state.name = name;
        stage = snapshots[name];
        previous = undefined;
        const windows = (stages.includes(name) ? stages : [name])
            .flatMap(n => Object.values(snapshots[n].windows)).flat();
        slider.min = start = Math.min(...windows);
        slider.max = end = Math.max(...windows);
        const refs = name === 'Rescued' ? stages : name === 'Disrupted' ? stages.slice(0,2) : [name];
        events = [...new Set([start, end, ...refs.flatMap(n =>
            snapshots[n].transfers.flatMap(t => [t.start, t.end]))])]
            .sort((a,b) => a-b);
        const demo = !stages.includes(name);
        q('.outcome')?.toggleAttribute('hidden', demo);
        q('.sequence')?.toggleAttribute('hidden', demo);
        q('.preset span')?.toggleAttribute('hidden', demo);
        q('.stage-total').textContent = name + ' recovery · ' + stage.recovery.toFixed(4) + ' kWh';
        const selected = q('.pick[aria-pressed=true]').dataset.choice;
        const litres = (stage.litres || snapshots.Baseline.litres)?.[selected];
        if (litres !== undefined) q('.litres').textContent = litres.toLocaleString('en-US') + ' L';
        q('.interval').textContent = stage.windows[selected].map(t => clockText(t).slice(0,5)).join(' – ');
        const key = name === 'Rescued' && Object.keys(stage.windows).find(k =>
            stage.windows[k][0] !== snapshots.Disrupted.windows[k][0]);
        shift.hidden = !key;
        if (key) {
            const before = snapshots.Disrupted.windows[key], after = stage.windows[key];
            shiftedWindow = after;
            q('.shift-label').textContent = key + ' · Thermal start ' +
                [before, after].map(w => clockText(w[0]).slice(0,5)).join(' → ');
            [before, after].forEach(([a,b],i) => {
                const bar = q(i ? '.new-slot' : '.old-slot');
                if (bar.style) {
                    bar.style.left = (100 * (a - start) / (end - start)) + '%';
                    bar.style.width = (100 * (b - a) / (end - start)) + '%';
                }
            });
        }
        let target = state.minute ?? start;
        // Keep a comparable timestamp if it still shows a transfer or interruption.
        // Otherwise a previous stage's end can leave the new selection entirely idle.
        if (switching) {
            const shown = flowState(snapshots, name, target);
            if (!(shown.active.length || shown.signal)) {
                target = events.find(t => {
                    const candidate = flowState(snapshots, name, t);
                    return candidate.signal || candidate.active.length;
                }) ?? start;
            }
        }
        seek(target, resume);
    }
    on(scenario, 'change', () => load(scenario.value, false, true));
    on(q('.play'), 'click', () => seek(state.minute >= end ? start : state.minute, !state.running));
    on(q('.replay'), 'click', () => seek(start, true));
    on(q('.reset'), 'click', () => { speed.value = state.speed = 5; seek(start); });
    on(slider, 'input', () => seek(Number(slider.value)));
    on(q('.prev'), 'click', () => seek(events.filter(t => t < state.minute).pop() ?? start));
    on(q('.next'), 'click', () => seek(events.find(t => t > state.minute) ?? end));
    on(speed, 'change', () => { state.speed = Number(speed.value); seek(state.minute, state.running); });
    on(reduce, 'change', () => { state.reduced = reduce.checked; seek(state.minute, state.running); });
    on(document, 'visibilitychange', () => { if (document.hidden) seek(state.minute); });
    load(state.name, state.running);
    return () => { listeners.abort(); cancel(); };
}
