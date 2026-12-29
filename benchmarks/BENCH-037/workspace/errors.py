class ConfigError(Exception):
    pass


class FlagCycleError(ConfigError):
    pass
