"""
engine/applylinks: apply links found in hiring posts (job boards, forms, careers pages), next to the email flow.
  links.py   find and classify links in post text (no network)
  enrich.py  follow short links (robots.txt-checked) and read job details from the company's job board
  main.py    `job-applier --apply-links`: build the list from saved posts, check it, export / open it
"""
