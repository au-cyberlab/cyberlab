import datetime as dt
import sys
from inspect import getframeinfo, stack
from pathlib import Path

class Log:
	def __init__(self, msg, level="info", file="<file>", function="<module>", colour="\x1b[1;38;5;8;49m"):
		self.msg = msg.replace("\n", "\n    ")
		self.level = level
		self.file = file
		self.function = function if function != "<module>" else "main"
		self.timestamp = dt.datetime.now()
		self.colour = colour

	def formatTime(self):
		return self.timestamp.strftime("[%Y-%m-%d %H:%M:%S]")

	def consoleFormat(self):
		return f"{self.formatTime()} | {self.colour}{self.level.upper():<7}\x1b[0m | [{self.function}]: {self.msg} \x1b[0;38;5;8;49m({self.file})\x1b[0m"

	def textFormat(self):
		return f"{self.formatTime()} | {self.level.upper():<7} | [{self.function}]: {self.msg} ({self.file})\n"


class Logger:
	_write = True
	_notifs = True
	_log_levels = {
		"debug": ["debug", "info", "warning", "error", "fatal"],
		"info": ["info", "warning", "error", "fatal"],
		"warn": ["warning", "error", "fatal"],
		"error": ["error", "fatal"],
		"all": ["debug", "info", "warning", "error", "fatal"],
		"none": []
	}
	_log_path = Path("./logs")
	_log_level = "info"
	_logs = []
	_colours = {
		"info": "\x1b[1;38;5;8;49m",
		"debug": "\x1b[1;38;5;128;49m",
		"warning": "\x1b[1;38;5;221;49m",
		"error": "\x1b[1;38;5;160;49m",
		"fatal": "\x1b[1;38;5;198;49m"
	}
	
	@classmethod
	def disableLogWrites(cls):
		cls._write = False

	@classmethod
	def disableNotifs(cls):
		cls._notifs = False

	@classmethod
	def init(cls, level):
		Path(f"{cls._log_path}/run.log").unlink(missing_ok=True)
		if level not in cls._log_levels:
			cls.warn(msg=f"{level} is not a valid log level. Please select from debug, info, warn, error, all, or none. Defaulting to log level info")
		else:
			cls.setLogLevel(level)

	@classmethod
	def setLogLevel(cls, level):
		cls._log_level = level

	@classmethod
	def log(cls, msg, level="info", file="<file>", function="<function>"):
		_log = Log(msg, level, file, function, cls._colours[level])
		cls._logs.append(_log)

		if cls._write:
			cls.writeLog(_log)

		if level in cls._log_levels[cls._log_level]:
			print(_log.consoleFormat())

	@classmethod
	def fatal(cls, msg, title="FATAL ERROR"):
		curr_stack = stack()
		caller = getframeinfo(curr_stack[1][0])

		cls.notice(msg=msg, notice_type="error", title=title)

		msg += "\nTraceback (most recent call first):"
		for i in range(len(curr_stack)-1):
			frame = getframeinfo(curr_stack[i+1][0])
			msg += f"\n  {frame.function.replace('<module>', 'main')}() in {frame.filename}:{frame.lineno}"

		cls.log(msg=msg, level="fatal", file=f"{caller.filename.split('/')[-1]}:{caller.lineno}", function=f"{caller.function}")
		sys.exit(1)

	@classmethod
	def error(cls, msg):
		caller = getframeinfo(stack()[1][0])
		cls.log(msg=msg, level="error", file=f"{caller.filename.split('/')[-1]}:{caller.lineno}", function=f"{caller.function}")

	@classmethod
	def warn(cls, msg):
		caller = getframeinfo(stack()[1][0])
		cls.log(msg=msg, level="warning", file=f"{caller.filename.split('/')[-1]}:{caller.lineno}", function=f"{caller.function}")

	@classmethod
	def debug(cls, msg):
		caller = getframeinfo(stack()[1][0])
		cls.log(msg=msg, level="debug", file=f"{caller.filename.split('/')[-1]}:{caller.lineno}", function=f"{caller.function}")

	@classmethod
	def info(cls, msg):
		caller = getframeinfo(stack()[1][0])
		cls.log(msg=msg, level="info", file=f"{caller.filename.split('/')[-1]}:{caller.lineno}", function=f"{caller.function}")

	@classmethod
	def notice(cls, title="", msg="", notice_type="notice"):
		if not cls._notifs:
			return
		log_path = Path("./logs")
		log_path.mkdir(exist_ok=True)
		with open(f"{log_path}/notifs.txt", "a") as f:
			f.write(f"::{notice_type} title={title}::{msg}\n")

	@classmethod
	def writeLog(cls, log):
		cls._log_path.mkdir(exist_ok=True)
		with open(f"{cls._log_path}/run.log", "a") as f:
			f.write(log.textFormat())


if __name__ == "__main__":
	Logger.info("THIS IS INFO")
	Logger.debug("THIS IS DEBUG")
	Logger.warn("THIS IS WARNING")
	Logger.error("THIS IS ERROR")
	Logger.fatal("THIS IS FATAL")
