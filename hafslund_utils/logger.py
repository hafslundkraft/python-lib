import logging
import sys


def initialize_logger(log_level=logging.INFO):
    """Create a logger with stdout for info/debug and stderr for warnings/errors."""

    class InfoFilter(logging.Filter):
        def filter(self, rec):
            return rec.levelno in (logging.DEBUG, logging.INFO)

    format_str = '%(asctime)s - %(levelname)s - %(message)s'
    datefmt_str = '%Y-%m-%d %H:%M:%S'
    formatter = logging.Formatter(format_str, datefmt_str)
    logger = logging.getLogger("hafslund_utils")
    logger.setLevel(log_level)
    logger.propagate = False

    # Clear existing handlers to avoid duplicate logs when initializing multiple times.
    if logger.handlers:
        logger.handlers.clear()

    h1 = logging.StreamHandler(sys.stdout)
    h1.setFormatter(formatter)
    h1.setLevel(logging.DEBUG)
    h1.addFilter(InfoFilter())

    h2 = logging.StreamHandler()
    h2.setFormatter(formatter)
    h2.setLevel(logging.WARNING)

    logger.addHandler(h1)
    logger.addHandler(h2)
    return logger
