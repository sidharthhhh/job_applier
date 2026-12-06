"""
engine/core/settings/profile_env.py - One profile's merged settings, as Config.load reads them:
root .env < profiles/<name>/profile.env < shell environment.
"""


class ProfileEnv:
    def __init__(self, profile: str, profile_vals: dict[str, str], env: dict[str, str], shell: dict[str, str]):
        self.profile = profile                  # the requested profile name ("default" = the root .env person)
        self.profile_vals = profile_vals        # profiles/<name>/profile.env only
        self.env = env                          # everything merged
        self.shell = shell                      # variables exported in the shell (they always win)

    def get(self, key: str, default: str = "") -> str:
        val = self.env.get(key)
        return default if val is None else str(val)

    def personal(self, key: str, default: str = "") -> str:
        """For named profiles, never leak another person's info from root .env."""
        if self.profile != "default":
            if key in self.shell:
                return str(self.shell[key])
            val = self.profile_vals.get(key)
            return default if val is None else str(val)
        return self.get(key, default)
