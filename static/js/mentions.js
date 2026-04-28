// Songbox: @song autocomplete + @time click-to-play
(function () {
    let dropdown = null;
    let activeTA = null;
    let activeIndex = 0;
    let results = [];
    let tokenStart = -1;
    let debounceTimer = null;

    function ensureDropdown() {
        if (dropdown) return dropdown;
        dropdown = document.createElement('div');
        dropdown.id = 'mention-dropdown';
        dropdown.className = 'mention-dropdown';
        dropdown.style.position = 'absolute';
        dropdown.style.display = 'none';
        document.body.appendChild(dropdown);
        return dropdown;
    }

    function hideDropdown() {
        if (dropdown) dropdown.style.display = 'none';
        activeTA = null;
        tokenStart = -1;
        results = [];
        activeIndex = 0;
    }

    function positionDropdown(ta) {
        const rect = ta.getBoundingClientRect();
        dropdown.style.left = (rect.left + window.scrollX) + 'px';
        dropdown.style.top = (rect.bottom + window.scrollY + 4) + 'px';
        dropdown.style.minWidth = Math.min(rect.width, 400) + 'px';
    }

    function esc(s) {
        return String(s).replace(/[<>&"']/g,
            c => ({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'}[c]));
    }

    function renderDropdown() {
        if (!results.length) {
            dropdown.innerHTML = '<div class="mention-empty">No matches</div>';
            dropdown.style.display = 'block';
            return;
        }
        dropdown.innerHTML = results.map((r, i) =>
            `<div class="mention-item${i === activeIndex ? ' active' : ''}" data-idx="${i}">` +
                (r.artwork_url ? `<img src="${esc(r.artwork_url)}" alt="">` : '') +
                `<div class="mi-text"><div class="mi-title">${esc(r.title)}` +
                    (r.source === 'itunes' ? ' <span class="mi-src">iTunes</span>' : '') +
                `</div>` +
                `<div class="mi-artist">${esc(r.artist)}</div></div>` +
            `</div>`
        ).join('');
        dropdown.style.display = 'block';
        dropdown.querySelectorAll('.mention-item').forEach(el => {
            el.addEventListener('mousedown', (e) => {
                e.preventDefault();
                const i = Number(el.dataset.idx);
                insertMention(results[i]);
            });
        });
    }

    async function insertMention(song) {
        if (!activeTA || tokenStart < 0) return;

        let songId = song.id;
        // iTunes-only result: import it into local DB so we can address it by id.
        if (!songId && song.source === 'itunes' && song.itunes_id) {
            try {
                const fd = new FormData();
                fd.append('itunes_id', song.itunes_id);
                const resp = await fetch('/api/songs/import', { method: 'POST', body: fd });
                if (!resp.ok) {
                    if (resp.status === 401) alert('Log in to mention songs.');
                    hideDropdown();
                    return;
                }
                const data = await resp.json();
                songId = data.id;
            } catch (e) {
                hideDropdown();
                return;
            }
        }
        if (!songId) { hideDropdown(); return; }

        const val = activeTA.value;
        const before = val.slice(0, tokenStart);
        const after = val.slice(activeTA.selectionStart);
        const tok = `@song:${songId} `;
        activeTA.value = before + tok + after;
        const pos = before.length + tok.length;
        activeTA.selectionStart = activeTA.selectionEnd = pos;
        activeTA.focus();
        hideDropdown();
    }

    function fetchMatches(q) {
        clearTimeout(debounceTimer);
        debounceTimer = setTimeout(() => {
            fetch('/api/songs?q=' + encodeURIComponent(q))
                .then(r => r.json())
                .then(data => {
                    results = data.results || [];
                    activeIndex = 0;
                    renderDropdown();
                })
                .catch(() => {
                    results = [];
                    renderDropdown();
                });
        }, 120);
    }

    function findToken(ta) {
        const pos = ta.selectionStart;
        const val = ta.value;
        // Walk back to find '@', but only if the token is @ followed by non-space chars
        let i = pos - 1;
        while (i >= 0 && !/\s/.test(val[i]) && val[i] !== '@') i--;
        if (i < 0 || val[i] !== '@') return null;
        // Word boundary check: char before @ must be start or whitespace
        if (i > 0 && !/\s/.test(val[i - 1])) return null;
        const after = val.slice(i + 1, pos);
        // Don't trigger for already-resolved mentions of any kind
        if (/^(song|time|compare|composer|yt-link):/.test(after)) return null;
        return { start: i, query: after };
    }

    function handleInput(e) {
        const ta = e.target;
        const tok = findToken(ta);
        if (!tok) return hideDropdown();
        if (tok.query.length < 1) return hideDropdown();
        activeTA = ta;
        tokenStart = tok.start;
        ensureDropdown();
        positionDropdown(ta);
        fetchMatches(tok.query);
    }

    function handleKeydown(e) {
        if (!activeTA || !dropdown || dropdown.style.display === 'none') return;
        if (e.key === 'ArrowDown') {
            e.preventDefault();
            if (results.length) {
                activeIndex = (activeIndex + 1) % results.length;
                renderDropdown();
            }
        } else if (e.key === 'ArrowUp') {
            e.preventDefault();
            if (results.length) {
                activeIndex = (activeIndex - 1 + results.length) % results.length;
                renderDropdown();
            }
        } else if (e.key === 'Enter' || e.key === 'Tab') {
            if (results.length) {
                e.preventDefault();
                insertMention(results[activeIndex]);
            }
        } else if (e.key === 'Escape') {
            hideDropdown();
        }
    }

    document.addEventListener('input', (e) => {
        if (e.target.matches && e.target.matches('textarea.mention-aware')) handleInput(e);
    });
    document.addEventListener('keydown', (e) => {
        if (e.target.matches && e.target.matches('textarea.mention-aware')) handleKeydown(e);
    });
    document.addEventListener('click', (e) => {
        if (!e.target.closest('textarea.mention-aware') && !e.target.closest('#mention-dropdown')) {
            hideDropdown();
        }
    });
    window.addEventListener('scroll', () => {
        if (activeTA) positionDropdown(activeTA);
    }, true);
})();


// @song hovercard
(function () {
    let card = null;
    let hideTimer = null;

    function ensureCard() {
        if (card) return card;
        card = document.createElement('div');
        card.className = 'song-hovercard';
        card.style.position = 'absolute';
        card.style.display = 'none';
        card.addEventListener('mouseenter', () => clearTimeout(hideTimer));
        card.addEventListener('mouseleave', scheduleHide);
        document.body.appendChild(card);
        return card;
    }

    function scheduleHide() {
        clearTimeout(hideTimer);
        hideTimer = setTimeout(() => { if (card) card.style.display = 'none'; }, 120);
    }

    function esc(s) {
        return String(s).replace(/[<>&"']/g,
            c => ({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'}[c]));
    }

    function show(a) {
        const c = ensureCard();
        clearTimeout(hideTimer);
        const sid = a.dataset.songId;
        const title = a.dataset.title || '';
        const artist = a.dataset.artist || '';
        const artwork = a.dataset.artwork || '';
        c.innerHTML =
            (artwork ? `<img src="${esc(artwork)}" alt="">` : '<div class="hc-placeholder"></div>') +
            `<div class="hc-body">` +
                `<div class="hc-title">${esc(title)}</div>` +
                `<div class="hc-artist">${esc(artist)}</div>` +
                `<div class="hc-actions">` +
                    `<a href="/song/${sid}">Open</a>` +
                    `<a href="/song/${sid}/discuss">Discuss</a>` +
                `</div>` +
            `</div>`;
        const r = a.getBoundingClientRect();
        c.style.left = (r.left + window.scrollX) + 'px';
        c.style.top = (r.bottom + window.scrollY + 6) + 'px';
        c.style.display = 'flex';
    }

    document.addEventListener('mouseover', (e) => {
        const a = e.target.closest('a.mention-song');
        if (!a) return;
        show(a);
    });
    document.addEventListener('mouseout', (e) => {
        const a = e.target.closest('a.mention-song');
        if (!a) return;
        scheduleHide();
    });
})();


// YouTube iframe modal for @yt-link chips
(function () {
    let modal = null;

    function ensureModal() {
        if (modal) return modal;
        modal = document.createElement('div');
        modal.className = 'yt-modal';
        modal.innerHTML =
            '<div class="yt-modal-backdrop"></div>' +
            '<div class="yt-modal-content">' +
                '<button type="button" class="yt-close" aria-label="Close">×</button>' +
                '<div class="yt-iframe-wrap"></div>' +
            '</div>';
        modal.addEventListener('click', (e) => {
            if (e.target.classList.contains('yt-modal-backdrop') ||
                e.target.closest('.yt-close')) close();
        });
        document.body.appendChild(modal);
        return modal;
    }

    function close() {
        if (!modal) return;
        modal.style.display = 'none';
        const wrap = modal.querySelector('.yt-iframe-wrap');
        if (wrap) wrap.innerHTML = '';
    }

    const YT_ID = /^[A-Za-z0-9_-]{11}$/;

    document.addEventListener('click', (e) => {
        const btn = e.target.closest('.mention-yt');
        if (!btn) return;
        e.preventDefault();
        const videoId = btn.dataset.videoId || '';
        if (!YT_ID.test(videoId)) return;
        const start = parseInt(btn.dataset.start, 10) || 0;
        const m = ensureModal();
        const src = 'https://www.youtube.com/embed/' + encodeURIComponent(videoId) +
                    '?autoplay=1&rel=0&modestbranding=1&start=' + start;
        m.querySelector('.yt-iframe-wrap').innerHTML =
            '<iframe src="' + src + '" ' +
            'allow="autoplay; encrypted-media; picture-in-picture" allowfullscreen></iframe>';
        m.style.display = 'flex';
    });

    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') close();
    });
})();


// Timestamp click-to-play
(function () {
    let player = null;
    let activeBtn = null;
    let stopWatcher = null;

    function getPlayer() {
        if (!player) {
            player = new Audio();
            player.preload = 'none';
        }
        return player;
    }

    function stop() {
        const p = getPlayer();
        p.pause();
        if (stopWatcher) {
            p.removeEventListener('timeupdate', stopWatcher);
            stopWatcher = null;
        }
        if (activeBtn) {
            activeBtn.classList.remove('playing');
            activeBtn = null;
        }
    }

    document.addEventListener('click', (e) => {
        const btn = e.target.closest('.mention-time');
        if (!btn) return;
        e.preventDefault();
        const p = getPlayer();

        if (activeBtn === btn && !p.paused) {
            stop();
            return;
        }
        stop();

        const preview = btn.dataset.preview;
        const start = parseFloat(btn.dataset.start) || 0;
        const end = parseFloat(btn.dataset.end) || 30;
        const PREVIEW_MAX = 30;

        // iTunes preview is a 30-second clip. If the requested range is outside
        // the preview window, fall back to playing the whole 30s preview.
        // If only partially outside, clip end at 30.
        let seekTo, stopAt;
        if (start >= PREVIEW_MAX) {
            seekTo = 0;
            stopAt = PREVIEW_MAX;
        } else {
            seekTo = Math.max(start, 0);
            stopAt = Math.min(end, PREVIEW_MAX);
        }

        if (p.src !== preview) p.src = preview;
        p.currentTime = seekTo;
        p.play().catch(() => {});
        activeBtn = btn;
        btn.classList.add('playing');

        stopWatcher = () => {
            if (p.currentTime >= stopAt) stop();
        };
        p.addEventListener('timeupdate', stopWatcher);
        p.addEventListener('ended', stop, { once: true });
    });
})();
