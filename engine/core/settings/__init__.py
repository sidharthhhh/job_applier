"""
engine/core/settings/ - The setting groups Config is assembled from, one mixin per concern:
  candidate.py  who you are: name, role, skills, contacts and the facts job forms ask for
  targeting.py  which jobs to look for: LinkedIn / Kubernetes queries, role keywords, role terms
  ai.py         which AI providers to call, in what order, with which model
profile_env.py is the reader every group loads from. Use them through Config (engine/core/config.py).
"""
