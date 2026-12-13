"""Temperature conversion for values exposed by the command line utility."""


def celsius_to_fahrenheit(celsius: float) -> float:
    """Keep one decimal place after converting a decoded Celsius value."""
    return round(celsius * 9 / 5 + 32, 1)
