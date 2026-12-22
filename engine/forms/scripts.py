"""
engine/forms/scripts.py — the page scripts that read and fill an application form (run with element.evaluate).

How a question's text is found (page layout, not class names, so it works on any site's markup):
  1. the field's own unique <label for>, aria-label / aria-labelledby, a <label> wrapping only it, or the legend
     of a fieldset holding only it;
  2. otherwise the text between the previous field and this one, limited to the block the field sits in. The
     first field never takes the form's header (job title, pay, location) as its question; a floating label
     after the box is used when nothing comes before it.
An option's text comes from its own label or wrapper, so a radio's option is "Yes", never the whole question.
A control inside another control (ARIA 1.1 combobox: <div role=combobox><input></div>) counts as one field.
"""

# Links / buttons that send you to the company's own site ("Apply on company website", "Apply externally")
GOES_ELSEWHERE_JS = (r"/\b(?:apply|continue|proceed)\b.{0,40}\b(?:website|site|careers?|portal)\b"
                     r"|\bappl\w*\s+(?:externally|elsewhere)\b|\bexternal\s+(?:site|application|link)\b/i")

# Shared by the scripts below; expects the form's root element as `m`.
HELPERS_JS = r"""
    const textOf = el => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
    const esc = s => (window.CSS && CSS.escape) ? CSS.escape(s) : s.replace(/"/g, '\\"');
    const visible = el => !!(el.offsetParent || el.getClientRects().length);
    // a bot trap: a text box people can't see (1 px, off the page, see-through) or named to be left empty
    const honeypot = el => {
        const r = el.getBoundingClientRect(), st = getComputedStyle(el);
        const name = [el.name, el.id, el.getAttribute('data-automation-id'), el.getAttribute('autocomplete'),
                      typeof el.className === 'string' ? el.className : ''].join(' ');
        return r.width < 4 || r.height < 4 || r.right + window.scrollX <= 0 || r.bottom + window.scrollY <= 0 ||
            st.opacity === '0' || st.visibility === 'hidden' ||
            /honey|beecatcher|bot.?trap|leave.?(?:this.?)?(?:field.?)?(?:blank|empty)|(?:^|[\s_-])hp(?:[_-]|$)/i.test(name);
    };
    // every control marks the edge of a question, even ones never answered here (file uploads, custom pickers)
    const CONTROL = 'input:not([type="hidden"]), textarea, select, [role="combobox"], [role="radio"], ' +
                    '[role="checkbox"], [role="listbox"], [contenteditable="true"]';
    // text that never belongs to a question: options, buttons, error messages, placeholders, screen-reader notes
    const NOISE = 'script, style, noscript, template, option, button, [role="option"], [role="alert"], [aria-live], ' +
                  '[aria-hidden="true"], [class*="error" i], [class*="invalid" i], [class*="placeholder" i]';
    const outerOf = el => {
        let o = el;
        for (let a = el.parentElement; a && a !== m; a = a.parentElement) if (a.matches(CONTROL)) o = a;
        return o;
    };
    const isOuter = el => outerOf(el) === el;
    const controlsIn = el => [el, ...el.querySelectorAll(CONTROL)].filter(c => c.matches(CONTROL) && isOuter(c)).length;
    const isSearchable = el => el.getAttribute('role') === 'combobox' || !!el.getAttribute('aria-autocomplete') ||
        !!el.closest('[role="combobox"], [class*="select__"], [class*="Select-"]');

    // the form's visible text pieces and its (outermost) controls, in page order
    const tokens = [];
    const where = new Map();
    const walker = document.createTreeWalker(m, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
        acceptNode(node) {
            if (node.nodeType === Node.TEXT_NODE) {
                const p = node.parentElement;      // text inside a control is its value or an option, not a question
                if (!node.nodeValue.trim() || (p && p.closest(CONTROL))) return NodeFilter.FILTER_SKIP;
                return NodeFilter.FILTER_ACCEPT;
            }
            if (node.matches(CONTROL)) return isOuter(node) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP;
            if ((node.matches(NOISE) || !visible(node)) && !node.querySelector(CONTROL)) return NodeFilter.FILTER_REJECT;
            return NodeFilter.FILTER_SKIP;
        }
    });
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        if (node.nodeType === Node.TEXT_NODE) tokens.push({node, text: node.nodeValue.replace(/\s+/g, ' ').trim()});
        else { where.set(node, tokens.length); tokens.push({el: node}); }
    }
    const ownText = box => tokens.filter(t => t.node && box.contains(t.node)).map(t => t.text).join(' ').trim();

    // the largest wrapper around one control that holds no other control
    function ownBox(el) {
        el = outerOf(el);
        let box = null;
        for (let p = el.parentElement; p && p !== m && controlsIn(p) === 1; p = p.parentElement) box = p;
        return box;
    }
    function uniqueLabel(el) {
        if (!el.id || m.querySelectorAll(`[id="${esc(el.id)}"]`).length !== 1) return '';
        const ls = m.querySelectorAll(`label[for="${esc(el.id)}"]`);
        return ls.length === 1 ? ownText(ls[0]) || textOf(ls[0]) : '';
    }
    function labelledBy(el) {
        const lb = el.getAttribute('aria-labelledby');
        return lb ? lb.split(/\s+/).map(id => textOf(document.getElementById(id))).join(' ').trim() : '';
    }
    const ariaLabel = el => (el.getAttribute('aria-label') || '').trim();
    function commonParent(els) {
        let p = els[0].parentElement;
        while (p && p !== m && !els.every(e => p.contains(e))) p = p.parentElement;
        return p || m;
    }
    // the text between the previous control and these controls; skip: wrappers whose text is not the question
    function textBefore(given, skip) {
        const own = [...new Set(given.map(outerOf))];
        const idx = own.map(e => where.get(e)).filter(i => i !== undefined);
        if (!idx.length) return '';
        const mine = new Set(own);
        const start = Math.min(...idx);
        let prev = null;
        for (let j = start - 1; j >= 0; j--) if (tokens[j].el && !mine.has(tokens[j].el)) { prev = tokens[j].el; break; }
        const prevBox = prev ? ownBox(prev) : null;       // the previous field's own wrapper (its hint, its errors)
        const found = [];
        for (let j = start - 1; j >= 0; j--) {
            const t = tokens[j];
            if (t.el) { if (mine.has(t.el)) continue; break; }
            if ((prevBox && prevBox.contains(t.node)) || skip.some(b => b && b.contains(t.node))) continue;
            found.unshift(t);
        }
        // only the block the question sits in: the closest wrapper of this field holding some of that text
        let scope = own.length > 1 ? commonParent(own) : own[0].parentElement;
        while (scope && scope !== m && !found.some(t => scope.contains(t.node))) scope = scope.parentElement;
        let use = found;
        if (scope && scope !== m) use = found.filter(t => scope.contains(t.node));
        else if (!prev) {
            // the first field, with no text in its own block: only a label-like element right before it,
            // never the form's header (job title, pay, location)
            const sib = own[0].previousElementSibling;
            return sib && !controlsIn(sib) && textOf(sib).length <= 200 ? textOf(sib) : '';
        }
        const parts = [];
        let len = 0;
        for (let j = use.length - 1; j >= 0; j--) {
            if (len && len + use[j].text.length > 300) break;
            parts.unshift(use[j].text);
            len += use[j].text.length + 1;
        }
        return parts.join(' ').trim();
    }
    function textAfter(el, within) {
        const i = where.get(outerOf(el));
        const parts = [];
        if (i === undefined) return '';
        for (let j = i + 1; j < tokens.length && !tokens[j].el; j++) {
            if (within && !within.contains(tokens[j].node)) break;
            parts.push(tokens[j].text);
            if (parts.join(' ').length > 120) break;
        }
        return parts.join(' ').trim();
    }
    function questionFor(el) {
        const o = outerOf(el);
        const own = uniqueLabel(el) || ariaLabel(el) || labelledBy(el) ||
                    (o !== el ? uniqueLabel(o) || ariaLabel(o) || labelledBy(o) : '');
        if (own) return own;
        const wrap = o.closest('label');
        if (wrap && controlsIn(wrap) === 1 && ownText(wrap)) return ownText(wrap);
        const fs = o.closest('fieldset');
        if (fs && controlsIn(fs) === 1) { const lg = fs.querySelector('legend'); if (lg && textOf(lg)) return textOf(lg); }
        return textBefore([o], []) || textAfter(o, ownBox(o));
    }
    function optionBox(el) {
        const wrap = el.closest('label');
        if (wrap && controlsIn(wrap) === 1) return wrap;
        if (el.id && m.querySelectorAll(`label[for="${esc(el.id)}"]`).length === 1) return m.querySelector(`label[for="${esc(el.id)}"]`);
        return ownBox(el);
    }
    function optionText(el, group) {
        const box = optionBox(el);
        const t = box ? ownText(box) || textOf(box) : '';
        return t || ariaLabel(el) || textAfter(el, group) || el.value || '';
    }
    function groupQuestion(els, boxes, options) {
        const fs = els[0].closest('fieldset');
        if (fs && controlsIn(fs) === els.length) { const lg = fs.querySelector('legend'); if (lg && textOf(lg)) return textOf(lg); }
        const rg = els[0].closest('[role="radiogroup"], [role="group"]');
        if (rg && controlsIn(rg) === els.length) {
            const t = ariaLabel(rg) || labelledBy(rg);
            if (t) return t;
        }
        let q = textBefore(els, boxes);
        for (const o of options) if (o && q.endsWith(' ' + o)) q = q.slice(0, -o.length - 1).trim();
        return options.includes(q) ? '' : q;
    }
    const required = (el, q) => !!(el.required || el.getAttribute('aria-required') === 'true' ||
        outerOf(el).getAttribute('aria-required') === 'true' || /\*/.test(q || ''));
"""

# Script 1: every unanswered question (text boxes, rich-text boxes, dates, radios, checkboxes, dropdowns), each
# field tagged with data-ja-qid so the answers go back exactly where they belong.
EXTRACT_QUESTIONS_JS = "(m) => {\n" + HELPERS_JS + r"""
    const qs = [];
    let n = 0;
    // a second pass must never reuse markers from an earlier one (answers would land in the wrong field)
    for (const old of m.querySelectorAll('[data-ja-qid]')) {
        old.removeAttribute('data-ja-qid'); old.removeAttribute('data-ja-opt'); old.removeAttribute('data-ja-index');
    }
    const SKIP_TYPES = ['hidden', 'submit', 'button', 'file', 'radio', 'checkbox', 'password', 'search', 'image',
                        'reset', 'month', 'week', 'time', 'datetime-local', 'color', 'range'];

    for (const el of m.querySelectorAll('textarea, input, [contenteditable="true"]')) {
        let kind;
        if (el.tagName !== 'INPUT' && el.tagName !== 'TEXTAREA') {          // rich-text box
            if (!isOuter(el) || !visible(el) || textOf(el)) continue;
            kind = 'textarea';
        } else {
            const t = (el.type || 'text').toLowerCase();
            if (el.tagName !== 'TEXTAREA' && SKIP_TYPES.includes(t)) continue;
            if (el.disabled || el.readOnly || !visible(el) || honeypot(el) || (el.value && el.value.trim())) continue;
            // searchable dropdowns: typing an answer would only filter the list (EXTRACT_DROPDOWNS_JS handles them)
            if (isSearchable(el)) continue;
            kind = el.tagName === 'TEXTAREA' ? 'textarea' :
                   (['email', 'tel', 'url', 'number', 'date'].includes(t) ? t : 'text');
        }
        const qid = 'q' + (++n);
        el.setAttribute('data-ja-qid', qid);
        const q = questionFor(el);
        qs.push({qid, kind, question: q, placeholder: el.getAttribute('placeholder') || el.getAttribute('aria-placeholder') || '',
                 options: [], required: required(el, q), maxlength: el.maxLength > 0 ? el.maxLength : null});
    }

    // radio / checkbox groups: by name; unnamed radios by the wrapper that holds only them
    const groups = new Map();
    const anonBox = new Map();
    let anon = 0;
    for (const el of m.querySelectorAll('input[type="radio"], input[type="checkbox"]')) {
        if (el.disabled) continue;
        let key = el.type + ':' + (el.name || '');
        if (!el.name) {
            let found = null;
            if (el.type === 'radio') {
                for (let p = el.parentElement; p && p !== m; p = p.parentElement) {
                    const inside = Array.from(p.querySelectorAll(CONTROL));
                    if (inside.length > 1) {
                        if (inside.every(c => c.type === 'radio' && !c.name)) found = p;
                        break;
                    }
                }
            }
            if (found && !anonBox.has(found)) anonBox.set(found, 'radio:__anon' + (++anon));
            key = found ? anonBox.get(found) : el.type + ':__anon' + (++anon);
        }
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(el);
    }
    for (const els of groups.values()) {
        if (els[0].type === 'radio' && els.some(e => e.checked)) continue;
        if (els[0].type === 'checkbox' && els.every(e => e.checked)) continue;
        const qid = 'q' + (++n);
        els.forEach((e, i) => { e.setAttribute('data-ja-qid', qid); e.setAttribute('data-ja-opt', String(i)); });
        const group = commonParent(els.map(outerOf));
        const options = els.map(e => optionText(e, group));
        const boxes = els.map(optionBox);
        const kind = els[0].type === 'radio' ? 'radio' : (els.length > 1 ? 'checkboxes' : 'checkbox');
        let q = groupQuestion(els, boxes, options);
        if (kind === 'checkbox' && (!q || q === options[0])) q = options[0];
        const rg = els[0].closest('[role="radiogroup"]');
        qs.push({qid, kind, question: q, placeholder: '', options: kind === 'checkbox' ? [] : options,
                 required: els.some(e => e.required) || /\*/.test(q || '') ||
                           !!(rg && rg.getAttribute('aria-required') === 'true'), maxlength: null});
    }

    for (const sel of m.querySelectorAll('select')) {
        if (sel.disabled || (sel.selectedIndex > 0 && sel.value)) continue;
        const qid = 'q' + (++n);
        sel.setAttribute('data-ja-qid', qid);
        const options = [], index = [];
        for (let i = 0; i < sel.options.length; i++) {
            const o = sel.options[i], t = (o.text || '').trim();
            if (i === 0 && (!o.value || /^(select|choose|please|--|-)/i.test(t))) continue;
            options.push(t); index.push(i);
        }
        sel.setAttribute('data-ja-index', JSON.stringify(index));
        const q = questionFor(sel);
        qs.push({qid, kind: 'select', question: q, placeholder: '', options, required: required(sel, q), maxlength: null});
    }
    return qs;
}"""

# Script 2: put the decided answers in (option answers arrive as option indexes, never as free text).
# Returns only the questions whose value really changed, so "something new was filled" can be trusted.
FILL_ANSWERS_JS = r"""(m, plan) => {
    const changed = [];
    function setVal(el, val) {
        if (el.tagName !== 'INPUT' && el.tagName !== 'TEXTAREA') {           // rich-text box
            if ((el.innerText || '').trim() === val.trim()) return false;
            el.focus();
            try { document.execCommand('selectAll', false); document.execCommand('insertText', false, val); } catch (e) {}
            if ((el.innerText || '').trim() !== val.trim()) el.innerText = val;
            el.dispatchEvent(new Event('input', { bubbles: true }));
            return true;
        }
        if (el.value === val) return false;
        const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
        const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
        if (setter) setter.call(el, val); else el.value = val;
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
        el.dispatchEvent(new Event('blur', { bubbles: true }));
        return true;
    }
    function tick(e) {
        if (e.checked) return false;
        try { (e.closest('label') || e).click(); } catch (x) {}
        if (!e.checked) { e.checked = true; e.dispatchEvent(new Event('change', { bubbles: true })); }
        return true;
    }
    for (const step of plan) {
        const els = Array.from(m.querySelectorAll(`[data-ja-qid="${step.qid}"]`));
        if (!els.length) continue;
        if (step.kind === 'select') {
            const sel = els[0];
            const map = JSON.parse(sel.getAttribute('data-ja-index') || '[]');
            const real = map[step.indexes[0]];
            if (real !== undefined && sel.selectedIndex !== real) {
                sel.selectedIndex = real;
                sel.dispatchEvent(new Event('change', { bubbles: true }));
                changed.push(step.qid);
            }
        } else if (step.kind === 'radio' || step.kind === 'checkboxes' || step.kind === 'checkbox') {
            let any = false;
            for (const e of els) {
                if (step.indexes.includes(Number(e.getAttribute('data-ja-opt') || '0'))) any = tick(e) || any;
            }
            if (any) changed.push(step.qid);
        } else if (setVal(els[0], step.value)) {
            changed.push(step.qid);
        }
    }
    return changed;
}"""

# Script 3: searchable dropdowns (react-select and similar) that are still empty, tagged data-ja-dd.
# Pickers without a text box (a button or div opening a list, e.g. Workday's) are tagged too, as "custom": they are
# opened by a click instead of typing.
EXTRACT_DROPDOWNS_JS = "(m) => {\n" + HELPERS_JS + r"""
    for (const old of m.querySelectorAll('[data-ja-dd]')) old.removeAttribute('data-ja-dd');
    function valueShown(el) {           // react-select shows the chosen value next to its (empty) input
        for (let p = outerOf(el).parentElement, i = 0; p && p !== m && i < 6; p = p.parentElement, i++) {
            if (controlsIn(p) > 1) break;
            const v = p.querySelector('[class*="singleValue" i], [class*="single-value" i], ' +
                                      '[class*="multiValue" i], [class*="multi-value" i]');
            if (v && textOf(v)) return true;
        }
        return false;
    }
    const out = [];
    let n = 0;
    for (const el of m.querySelectorAll('input')) {
        if (!isSearchable(el) || el.disabled || el.readOnly || !visible(el)) continue;
        if ((el.value && el.value.trim()) || valueShown(el)) continue;
        const id = 'd' + (++n);
        el.setAttribute('data-ja-dd', id);
        const q = questionFor(el);
        out.push({id, question: q, required: required(el, q), custom: false});
    }
    for (const el of m.querySelectorAll('[role="combobox"]:not(input), [aria-haspopup="listbox"]')) {
        if (el.querySelector('input') || !visible(el) || !isOuter(el)) continue;
        if (textOf(el) && !/^(?:select|choose|pick|please|--)/i.test(textOf(el))) continue;     // shows a choice
        const id = 'd' + (++n);
        el.setAttribute('data-ja-dd', id);
        const q = questionFor(el);
        out.push({id, question: q, required: required(el, q), custom: true});
    }
    return out;
}"""

# Script 4: the options of the open menu of dropdown `el`, tagged data-ja-ddopt. Only its own menu: another
# dropdown's menu that is still closing (or never closes) must not be read as this one's options. Looked for in
# order: the list `el` says it controls (aria-controls / aria-owns), then the dropdown's own block, then a menu
# rendered elsewhere on the page (a portal) that is not inside another dropdown's block.
DROPDOWN_OPTIONS_JS = r"""(el) => {
    const vis = e => !!(e.offsetParent || e.getClientRects().length);
    const OPT = '[role="option"], [id*="-option-"]';
    const PICKER = 'input[role="combobox"], input[aria-autocomplete], [role="combobox"], [data-ja-dd]';
    const usable = e => vis(e) && e.getAttribute('aria-disabled') !== 'true';
    const hasOptions = box => Array.from(box.querySelectorAll(OPT)).some(usable);
    const related = (a, b) => a === b || a.contains(b) || b.contains(a);
    for (const old of document.querySelectorAll('[data-ja-ddopt]')) old.removeAttribute('data-ja-ddopt');

    const pickers = Array.from(document.querySelectorAll(PICKER)).filter(vis);
    const others = el ? pickers.filter(x => !related(x, el)) : [];
    // a dropdown's block: the largest wrapper (a few levels up) holding no other dropdown
    function blockOf(x) {
        let box = x.parentElement;
        for (let p = box, i = 0; p && p !== document.body && i < 6; p = p.parentElement, i++) {
            if (pickers.some(y => !related(y, x) && p.contains(y))) break;
            box = p;
        }
        return box;
    }
    let scope = null;
    if (el) {
        const outer = el.closest('[role="combobox"]');
        for (const owner of [el, outer].filter(Boolean)) {
            for (const attr of ['aria-controls', 'aria-owns']) {
                for (const id of (owner.getAttribute(attr) || '').split(/\s+/).filter(Boolean)) {
                    const t = document.getElementById(id);
                    if (!scope && t && hasOptions(t)) scope = t;
                }
            }
        }
        if (!scope) {
            const box = blockOf(el);
            if (box && hasOptions(box)) scope = box;
        }
    }
    const elsewhere = others.map(blockOf).filter(Boolean);
    const out = [];
    for (const e of (scope || document).querySelectorAll(OPT)) {
        if (!usable(e) || (!scope && elsewhere.some(b => b.contains(e)))) continue;
        const t = (e.innerText || e.textContent || '').replace(/\s+/g, ' ').trim();
        if (!t || out.includes(t)) continue;
        e.setAttribute('data-ja-ddopt', String(out.length));
        out.push(t);
    }
    return out;
}"""

# Script 5: what a searchable dropdown shows as chosen ('' when nothing is).
DROPDOWN_VALUE_JS = r"""(el) => {
    const textOf = e => (e ? (e.innerText || e.textContent || '') : '').replace(/\s+/g, ' ').trim();
    for (let p = el.parentElement, i = 0; p && i < 6; p = p.parentElement, i++) {
        if (p.querySelectorAll('input:not([type="hidden"]), textarea, select').length > 1) break;
        const v = p.querySelector('[class*="singleValue" i], [class*="single-value" i], ' +
                                  '[class*="multiValue" i], [class*="multi-value" i]');
        if (v && textOf(v)) return textOf(v);
    }
    return (el.value || '').trim();
}"""

# Script 6: file upload boxes that are still empty, tagged data-ja-file.
EXTRACT_UPLOADS_JS = "(m) => {\n" + HELPERS_JS + r"""
    for (const old of m.querySelectorAll('[data-ja-file]')) old.removeAttribute('data-ja-file');
    const out = [];
    let n = 0;
    for (const el of m.querySelectorAll('input[type="file"]')) {
        if (el.disabled || (el.files && el.files.length)) continue;
        const id = 'f' + (++n);
        el.setAttribute('data-ja-file', id);
        const q = questionFor(el);
        out.push({id, question: q, accept: el.accept || '', required: required(el, q)});
    }
    return out;
}"""

# Script 7: the error messages a form shows after a failed send.
FORM_ERRORS_JS = r"""(m) => {
    const out = [];
    for (const el of m.querySelectorAll('[role="alert"], [aria-live="assertive"], [class*="error" i], [class*="invalid" i]')) {
        if (!(el.offsetParent || el.getClientRects().length) || el.querySelector('input, textarea, select')) continue;
        const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
        if (t && t.length < 200 && !out.includes(t)) out.push(t);
    }
    return out.slice(0, 6);
}"""

# Script 8: the form's send and next-step buttons, tagged data-ja-btn="send" / "next".
FORM_BUTTONS_JS = r"""(m) => {
    const goes = """ + GOES_ELSEWHERE_JS + r""";
    const txt = b => (b.innerText || b.value || b.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
    const off = b => !!(b.disabled || b.getAttribute('aria-disabled') === 'true');
    for (const old of m.querySelectorAll('[data-ja-btn]')) old.removeAttribute('data-ja-btn');
    let send = null, next = null, typed = null;
    for (const b of m.querySelectorAll('button, input[type="submit"]')) {
        if (!(b.offsetParent || b.getClientRects().length)) continue;
        const t = txt(b);
        if (goes.test(t) || /^(?:cancel|close|back|previous|go back|dismiss|×|x)$|^(?:cancel|close|back|go back)\b/i.test(t)) continue;
        if (/^(?:next|continue|save (?:and|&) continue|proceed|next step)\b/i.test(t)) { next = next || b; continue; }
        if (/^(?:send|submit)\b|\b(?:send|submit)\b.{0,20}\bapplication\b|^apply(?: now)?$/i.test(t)) send = send || b;
        // a button without a type attribute is a "submit" button too, so only an explicit type="submit" counts
        else if ((b.getAttribute('type') || '').toLowerCase() === 'submit') typed = typed || b;
    }
    send = send || typed;
    if (send) send.setAttribute('data-ja-btn', 'send');
    if (next) next.setAttribute('data-ja-btn', 'next');
    return {send: !!send, next: !!next, sendDisabled: !!(send && off(send)), nextDisabled: !!(next && off(next)),
            sendText: send ? txt(send) : ''};
}"""

# Script 9: a form that sends you to the company's own site instead of asking anything.
EXTERNAL_APPLY_JS = r"""(m) => {
    const goes = """ + GOES_ELSEWHERE_JS + r""";
    const text = el => (el.innerText || el.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
    for (const a of m.querySelectorAll('a[href]')) {
        let host = '';
        try { host = new URL(a.href, location.href).hostname; } catch (e) {}
        if (host && host !== location.hostname && !/(^|\.)(wellfound\.com|angel\.co)$/i.test(host) && goes.test(text(a)))
            return {href: a.href, text: text(a)};
    }
    for (const b of m.querySelectorAll('button, [role="button"]')) if (goes.test(text(b))) return {href: '', text: text(b)};
    return null;
}"""
