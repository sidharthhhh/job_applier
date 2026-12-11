"""
engine/forms — fill in job-application forms in a browser page (Wellfound's apply modal, other ATS forms).

  scripts.py  the page scripts: read every unanswered question (text boxes, radios, checkboxes, dropdowns,
              searchable dropdowns, file uploads, dates, rich-text boxes) with its own question text, put the
              answers back, read a form's error messages
  filler.py   fill_form(): read the form → answer it (engine/ai/form_answers.py: profile rules → one AI request
              → honest fallback) → put the answers in → a FillReport (what was filled, what is still missing)

Nothing here is tied to one site: a platform passes the page and the element that holds its form.
"""
