"""
personal/naukri/scraper/screening_form.py
Fills the static fields of Naukri's screening questionnaire in the page itself (one JavaScript pass):
text inputs, radio buttons and dropdowns, all from the candidate profile.
"""

from playwright.sync_api import Page


def fill_form_fields(page: Page, candidate: dict) -> list[str]:
    """
    Auto-detect and fill screening questionnaires and chatbot forms on Naukri:
    - Text inputs: CTC, Notice Period, Qualification, Experience, Location
    - Radio buttons: Work authorization, Relocation, Joining, Experience
    - Select dropdowns: Notice period, Education, Location
    """
    return page.evaluate(r"""c => {
        const logs = [];

        function setVal(el, val) {
            const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
            const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
            if (setter) setter.call(el, val);
            else el.value = val;
            el.dispatchEvent(new Event('input', { bubbles: true }));
            el.dispatchEvent(new Event('change', { bubbles: true }));
        }

        // 1. Text Inputs inside chatbot / questionnaire containers
        const inputs = document.querySelectorAll(
            '.chatbot_content input[type="text"], .chatbot_content input[type="number"], .chatbot_content textarea, ' +
            '.questContainer input[type="text"], .questContainer input[type="number"], .questContainer textarea, ' +
            'form[name="chatbotForm"] input, form[name="chatbotForm"] textarea, ' +
            '[class*="apply-dialog"] input, [class*="apply-dialog"] textarea, ' +
            '[class*="drawer"] input, [class*="drawer"] textarea, ' +
            '[role="dialog"] input, [role="dialog"] textarea'
        );

        for (const inp of inputs) {
            if (inp.disabled || inp.value.trim()) continue;

            // Find question label or container text
            let label = '';
            let p = inp.parentElement;
            for (let i = 0; i < 4 && p; i++) {
                const lbl = p.querySelector('label, [class*="label"], [class*="quest"], [class*="title"]');
                if (lbl && lbl !== inp && !lbl.querySelector('input')) {
                    label = lbl.innerText.toLowerCase();
                    break;
                }
                p = p.parentElement;
            }

            const name = (inp.name || '').toLowerCase();
            const placeholder = (inp.placeholder || '').toLowerCase();
            const ctx = `${label} ${name} ${placeholder}`;

            if (/first.*name|given.*name/i.test(ctx)) {
                const fname = c.first_name || '';
                setVal(inp, fname);
                logs.push(`Filled First Name: ${fname}`);
            } else if (/last.*name|family.*name|surname/i.test(ctx)) {
                const lname = c.last_name || '';
                setVal(inp, lname);
                logs.push(`Filled Last Name: ${lname}`);
            } else if (/full.*name|candidate.*name|^name$/i.test(ctx) || (ctx.includes('name') && !ctx.includes('company') && !ctx.includes('user') && !ctx.includes('skill') && !ctx.includes('college'))) {
                setVal(inp, c.name || '');
                logs.push(`Filled Full Name: ${c.name}`);
            } else if (/email|e-mail|mail/i.test(ctx)) {
                setVal(inp, c.email || '');
                logs.push(`Filled Email: ${c.email}`);
            } else if (/phone|mobile|tel|contact/i.test(ctx)) {
                const mob = /digit|number|10/i.test(ctx) ? (c.mobile_10 || '') : (c.mobile || '');
                setVal(inp, mob);
                logs.push(`Filled Phone: ${mob}`);
            } else if (/linkedin/i.test(ctx)) {
                setVal(inp, c.linkedin || '');
                logs.push(`Filled LinkedIn: ${c.linkedin}`);
            } else if (/github|\bgit\b/i.test(ctx)) {
                setVal(inp, c.github || '');
                logs.push(`Filled GitHub: ${c.github}`);
            } else if (/portfolio|website|link|url/i.test(ctx)) {
                setVal(inp, c.portfolio || c.github || c.linkedin || '');
                logs.push(`Filled Portfolio: ${c.portfolio}`);
            } else if (/(current|present).*(company|employer|organi[sz]ation)/i.test(ctx)) {
                setVal(inp, c.current_company || 'Available on request');
                logs.push(`Filled Current Company: ${c.current_company || '(not set)'}`);
            } else if (/relocat/i.test(ctx)) {
                setVal(inp, c.willing_to_relocate ? 'Yes' : 'No');
                logs.push(`Filled Relocation: ${c.willing_to_relocate ? 'Yes' : 'No'}`);
            } else if (/current.*(ctc|salary|package|compensation)|present.*(ctc|salary)/i.test(ctx)) {
                const val = /in.*lakh|lpa/i.test(ctx) ? (c.current_ctc_num || '') : (c.current_ctc || '');
                setVal(inp, val);
                logs.push(`Filled Current CTC: ${val}`);
            } else if (/expected.*(ctc|salary|package|compensation)|desired.*(ctc|salary)/i.test(ctx)) {
                const val = /in.*lakh|lpa/i.test(ctx) ? (c.expected_ctc_num || '') : (c.expected_ctc || '');
                setVal(inp, val);
                logs.push(`Filled Expected CTC: ${val}`);
            } else if (/ctc|salary|compensation/i.test(ctx)) {
                setVal(inp, c.expected_ctc || '');
                logs.push(`Filled Salary: ${c.expected_ctc}`);
            } else if (/notice|how.*soon|joining|when.*join|immediate.*join|start.*date|availability/i.test(ctx)) {
                const val = /in.*days|number/i.test(ctx) ? (c.notice_days || '0') : (c.immediate_joiner ? 'Immediate' : (c.notice_period || ''));
                setVal(inp, val);
                logs.push(`Filled Notice Period: ${val}`);
            } else if (/(how.*many|how.*much|years?|yrs?|experience.*in|experience.*with|exp.*in)/i.test(ctx) && !/total.*exp|overall.*exp|relevant.*exp/i.test(ctx)) {
                const lowCtx = ctx.toLowerCase();
                const isCore = (c.skills_list || []).some(sk => {
                    const k = String(sk).toLowerCase().trim();
                    if (!k) return false;
                    if (k.length <= 4) return new RegExp('\\b' + k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '\\b').test(lowCtx);
                    return lowCtx.includes(k);
                });
                const yrVal = isCore ? String(c.exp_years || '0') : String(c.other_skill_years || '1');
                setVal(inp, yrVal);
                logs.push(`Filled Skill Experience: ${yrVal} for [${label || name}]`);
            } else if (/relevant.*(exp|year)/i.test(ctx)) {
                setVal(inp, String(c.relevant_exp_years || ''));
                logs.push(`Filled Relevant Experience: ${c.relevant_exp_years}`);
            } else if (/year|total.*exp|experience/i.test(ctx)) {
                setVal(inp, String(c.exp_years || ''));
                logs.push(`Filled Total Experience: ${c.exp_years}`);
            } else if (/qualification|degree|education|highest.*study|college/i.test(ctx)) {
                setVal(inp, c.highest_qualification || '');
                logs.push(`Filled Qualification: ${c.highest_qualification}`);
            } else if (/current.*location|city|where.*located|based in/i.test(ctx)) {
                setVal(inp, c.current_location || '');
                logs.push(`Filled Location: ${c.current_location}`);
            } else if (/offer.*hand|any.*offer|competing.*offer/i.test(ctx)) {
                setVal(inp, String(c.offers_in_hand || '0'));
                logs.push(`Filled Offers in Hand: ${c.offers_in_hand}`);
            } else if (/project|achievement|describe|explain|why|interest|role|about/i.test(ctx)) {
                setVal(inp, c.value_proposition || `${c.role} with ${c.exp} of hands-on experience.`);
                logs.push(`Filled Project/Profile text for [${label || name}]`);
            } else if (/skill|tool|technolog|stack|framework/i.test(ctx)) {
                setVal(inp, c.skills || '');
                logs.push(`Filled Skills for [${label || name}]`);
            } else if (/ex-employee|ex.*employee|former.*employee|past.*employee|ex-any|worked.*before|previously.*employed/i.test(ctx)) {
                setVal(inp, 'No');
                logs.push(`Filled Ex-employee: No`);
            } else if (/having.*pf|have.*pf|pf.*deduction|provident.*fund|\bpf\b|epf|uan/i.test(ctx)) {
                setVal(inp, c.has_pf ? 'Yes' : 'No');
                logs.push(`Filled PF status: ${c.has_pf ? 'Yes' : 'No'}`);
            } else if (inp.type === 'number' || /pin.?code|zip|postal|digit|aadhaar|pan\b|date|dob/i.test(ctx)) {
                // Unknown numeric/ID field: leave blank rather than typing a wrong value
                logs.push(`Left blank (no profile data) for [${label || name}]`);
            } else {
                setVal(inp, 'Yes');
                logs.push(`Filled default 'Yes' for [${label || name}]`);
            }
        }

        // 2. Radio Groups
        const radioGroups = {};
        for (const r of document.querySelectorAll('.chatbot_content input[type="radio"], .questContainer input[type="radio"], [class*="drawer"] input[type="radio"], [role="dialog"] input[type="radio"], [class*="chatbot"] input[type="radio"]')) {
            if (!radioGroups[r.name]) radioGroups[r.name] = [];
            radioGroups[r.name].push(r);
        }
        for (const rname in radioGroups) {
            const group = radioGroups[rname];
            if (group.some(r => r.checked)) continue;

            // Find question text
            let qText = '';
            let p = group[0].parentElement;
            for (let i = 0; i < 4 && p; i++) {
                const heading = p.querySelector('label, [class*="quest"], [class*="title"]');
                if (heading && !heading.querySelector('input[type="radio"]')) {
                    qText = heading.innerText.toLowerCase();
                    break;
                }
                p = p.parentElement;
            }

            // Decide choice:
            // 30 Days / Immediate / Yes / No
            let target = 'yes';
            if (/previously|applied.*before|interviewed.*before|interviewed.*in|applied.*in|cooling|cool.*off|last.*6.*month/i.test(qText)) {
                target = 'no';
            } else if (/ex-employee|ex.*employee|former.*employee|past.*employee|ex-any|worked.*before|previously.*employed/i.test(qText)) {
                target = 'no';
            } else if (/bond|service.*agreement/i.test(qText)) {
                target = 'no';
            } else if (/having.*pf|have.*pf|pf.*deduction|provident.*fund|\bpf\b|epf|uan/i.test(qText)) {
                target = c.has_pf ? 'yes' : 'no';
            } else if (/notice|joining|when.*join|immediate.*join/i.test(qText)) {
                target = 'notice';
            } else if (/relocat/i.test(qText)) {
                target = c.willing_to_relocate ? 'yes' : 'no';
            }

            let chosen = null;
            if (target === 'notice' && c.immediate_joiner) {
                chosen = group.find(r => (((r.closest('label') || r.parentElement)?.innerText) || '').toLowerCase().includes('immediate')) || null;
            }
            for (const r of (chosen ? [] : group)) {
                const lbl = (r.closest('label') || r.parentElement)?.innerText.toLowerCase() || '';
                if (target === 'no' && (lbl.includes('no') || lbl.includes('never') || lbl.includes('not applied') || lbl.includes('first time'))) {
                    chosen = r;
                    break;
                } else if (target === 'notice' && (c.immediate_joiner
                        ? (lbl.includes('immediate') || /\b0\b|15 days or less|less than 15|within 15/.test(lbl))
                        : (lbl.includes(String(c.notice_days)) || (c.notice_days === '30' && lbl.includes('1 month'))))) {
                    chosen = r;
                    break;
                } else if (target === 'yes' && lbl.includes('yes')) {
                    chosen = r;
                    break;
                }
            }
            if (!chosen && target !== 'no') {
                chosen = group.find(r => /\byes\b/.test(((r.closest('label') || r.parentElement)?.innerText || '').toLowerCase())) || null;
            }
            if (!chosen) chosen = group[0];

            try { (chosen.closest('label') || chosen).click(); } catch (e) {}
            chosen.checked = true;
            chosen.dispatchEvent(new Event('change', { bubbles: true }));
            logs.push(`Selected radio '${target}' for [${qText.substring(0, 30)}...]`);
        }

        // 3. Dropdowns
        for (const sel of document.querySelectorAll('.chatbot_content select, .questContainer select, [class*="drawer"] select, [role="dialog"] select, [class*="chatbot"] select')) {
            if (sel.value && sel.selectedIndex > 0) continue;
            let chosenIndex = -1;
            for (let i = 1; i < sel.options.length; i++) {
                const optText = (sel.options[i].text || '').toLowerCase();
                const locParts = String(c.current_location || '').toLowerCase()
                    .split(/[,()\/]+/).map(x => x.trim()).filter(x => x.length > 3 && x !== 'india');
                for (const near of (c.location_nearby || [])) locParts.push(String(near).toLowerCase().trim());
                if (locParts.some(x => x.includes('delhi'))) locParts.push('delhi');
                const noticeHit = c.immediate_joiner ? /immediate|^0|15 days or less/.test(optText)
                                                     : (c.notice_days && optText.includes(String(c.notice_days)));
                const eduRe = /b\.?tech|bachelor|b\.?e\b|engineering/;
                const eduHit = eduRe.test(optText) && eduRe.test(String(c.highest_qualification || '').toLowerCase());
                if (noticeHit || eduHit || locParts.some(x => optText.includes(x)) || optText.trim() === 'yes') {
                    chosenIndex = i;
                    break;
                }
            }
            if (chosenIndex === -1 && sel.options.length > 1) chosenIndex = 1;
            if (chosenIndex > 0) {
                sel.selectedIndex = chosenIndex;
                sel.dispatchEvent(new Event('change', { bubbles: true }));
                logs.push(`Selected dropdown '${sel.options[chosenIndex].text.trim()}'`);
            }
        }

        return logs;
    }""", candidate)
