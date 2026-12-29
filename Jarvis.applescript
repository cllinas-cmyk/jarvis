-- The Jarvis app. It starts Jarvis, stays in the Dock, and stops Jarvis when you quit it.
property tool : "\"$HOME/Jarvis/jarvis.sh\" "
property checks : 0

on run
	set checks to 0
	do shell script tool & "start </dev/null >/dev/null 2>&1 &"
end run

on reopen
	do shell script tool & "show </dev/null >/dev/null 2>&1 &"
end reopen

on idle
	-- Give it ten minutes to start (Claude sign-in can take a while), then quit if Jarvis has stopped.
	set checks to checks + 1
	try
		do shell script tool & "alive"
		set checks to 60
	on error
		if checks > 60 then quit
	end try
	return 10
end idle

on quit
	try
		do shell script tool & "stop"
	end try
	continue quit
end quit
