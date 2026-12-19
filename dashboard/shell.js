export default function ({ parentElement, data, setTriggerValue }) {
    // Only server-built markup with escaped input fields crosses this boundary.
    const root = parentElement.querySelector('#workspace');
    const focus = root.getRootNode().activeElement;
    const choice = focus?.dataset?.choice;
    const fromAction = focus?.matches('.action, .link');
    root.disposePlayback?.();
    // Only changed thermal records or an explicit demo reset invalidate playback.
    const revision = data.independent ? root.revision : JSON.stringify([data.snapshots, data.demo]);
    const changed = root.revision !== revision;
    if (changed) {
        root.revision = revision;
        root.motionPreference = root.playback?.reduced ?? root.motionPreference;
        root.playback = null;
    }
    // Keep the factory nodes mounted across selection reruns so that the
    // previous highlight fades out and the flow animations stay continuous.
    const next = document.createElement('template');
    next.innerHTML = data.markup;
    const scene = root.querySelector('.scene');
    const incoming = next.content.querySelector('.scene');
    if (!changed && scene && incoming) {
        const selected = incoming.querySelector('.pick[aria-pressed=true]').dataset.choice;
        for (const button of scene.querySelectorAll('.pick')) {
            button.setAttribute('aria-pressed', String(button.dataset.choice === selected));
        }
        root.querySelector('.selected-name').textContent = next.content.querySelector('.selected-name').textContent;
        if (focus?.matches('.pick')) root.querySelector('.inspection').open = true;
        root.querySelector('.machine-info').replaceWith(next.content.querySelector('.machine-info'));
    } else {
        root.replaceChildren(next.content);
    }
    if (incoming) {
        try {
            root.disposePlayback = mountPlayback(root, data.snapshots);
        } catch {
            root.playback = null;
            root.classList.add('paused');
            const player = root.querySelector('.player');
            player.setAttribute('role', 'alert');
            player.textContent = 'Playback unavailable. See the rescue sequence and transfer tables below.';
        }
    } else if (root.playback) {
        root.playback.running = false;
    }
    const dispose = root.disposePlayback;
    const controls = [...root.querySelectorAll('button[data-choice]')];
    controls.find(button => button.dataset.choice === choice)?.focus({preventScroll: !fromAction});
    if (choice === 'Reveal') root.querySelector('.comparison')?.focus();
    if (root.submitted) {
        const target = root.querySelector('.prediction') || root.querySelector('[role=alert], .apply, .preset select');
        if (target) {
            if (target.getAttribute('role') === 'alert') target.tabIndex = -1;
            target.focus({preventScroll: !target.matches('.prediction')});
        }
        root.submitted = false;
    }
    if (choice === 'Lab' || choice === 'Demo') {
        const heading = root.querySelector('h1');
        heading.tabIndex = -1;
        heading.focus();
    }
    function choose(event) {
        const button = event.target.closest('button[data-choice]');
        if (button?.dataset.choice.startsWith('Buffer')) {
            // Send absolute state so duplicate callbacks cannot toggle twice or skip steps.
            const id = button.dataset.choice;
            const panel = root.querySelector('.storage');
            let storage = id, step = 0;
            if (id === 'Buffer') storage = panel ? null : 'BufferNormal';
            if (id === 'BufferPrev' || id === 'BufferNext') {
                storage = panel.querySelector('[aria-pressed=true]').dataset.choice;
                const size = Number(panel.dataset.count);
                step = (Number(panel.dataset.index) + (id === 'BufferNext' ? 1 : -1) + size) % size;
            }
            setTriggerValue('choice', JSON.stringify({storage, step}));
            return;
        }
        if (button?.matches('[data-choice^="Compare"], [data-choice="Reveal"], [data-choice="Band"]')) {
            button.textContent = 'Calculating…';
            button.setAttribute('aria-busy', 'true');
        }
        if (button) setTriggerValue('choice', button.dataset.choice);
    }
    function submit(event) {
        event.preventDefault();
        root.submitted = true;
        const values = Object.fromEntries(new FormData(event.target));
        setTriggerValue('choice', JSON.stringify(values));
    }
    function pending(event) {
        const form = event.target.closest('.filters');
        if (form?.classList.contains('lab')) root.querySelector('.prediction').hidden = true;
        if (form) form.dataset.pending = 'true';
    }
    function preset(event) {
        if (event.target.matches('.preset select')) event.target.form.requestSubmit();
    }
    root.addEventListener('input', pending);
    root.addEventListener('change', preset);
    root.addEventListener('submit', submit);
    root.addEventListener('click', choose);
    return () => {
        dispose?.();
        root.removeEventListener('input', pending);
        root.removeEventListener('change', preset);
        root.removeEventListener('submit', submit);
        root.removeEventListener('click', choose);
    };
}
