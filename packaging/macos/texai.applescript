-- texai, as an application to double-click.
--
-- It carries no texai of its own: only `uv`, which fetches the release this
-- machine is on and runs it (see Resources/launcher.sh), and this script, which
-- starts that and stops it. texai itself is the page that opens in the browser.
--
-- Compiled as a stay-open applet (osacompile -s): it sits in the Dock while
-- texai runs, a click on it brings the page back, and Quit stops texai.

property launcherPid : ""
property address : "http://127.0.0.1:8765/"

on resourcesPath()
	return (POSIX path of (path to me)) & "Contents/Resources/"
end resourcesPath

on statePath()
	return (POSIX path of (path to application support folder from user domain)) & "texai"
end statePath

on run
	set res to resourcesPath()
	set stateDir to statePath()
	do shell script "mkdir -p " & quoted form of stateDir

	-- Where the documents are: asked once. texai opens only what is under it.
	set folderFile to stateDir & "/folder"
	set docs to ""
	try
		set docs to do shell script "cat " & quoted form of folderFile
	end try
	if docs is "" then
		try
			set docs to POSIX path of (choose folder with prompt "Where are your LaTeX documents? texai opens only what is under the folder you choose.")
		on error
			quit
			return
		end try
		do shell script "printf %s " & quoted form of docs & " > " & quoted form of folderFile
	end if

	-- In the background, its words kept in a log: `do shell script` would
	-- otherwise wait for it to end.
	set launcherPid to do shell script "/bin/sh " & quoted form of (res & "start.sh") & " " & quoted form of res & " " & quoted form of stateDir & " " & quoted form of docs & " > " & quoted form of (stateDir & "/texai.log") & " 2>&1 & echo $!"
end run

-- A click on the Dock icon while it runs: the page again.
on reopen
	open location address
end reopen

-- Every few seconds: if texai has stopped by itself, say why and go too.
on idle
	if launcherPid is not "" then
		set alive to "yes"
		try
			do shell script "kill -0 " & launcherPid
		on error
			set alive to "no"
		end try
		if alive is "no" then
			set launcherPid to ""
			set said to ""
			try
				set said to do shell script "tail -n 12 " & quoted form of (statePath() & "/texai.log")
			end try
			display dialog "texai has stopped." & return & return & said buttons {"OK"} default button "OK" with icon caution
			quit
		end if
	end if
	return 5
end idle

on quit
	if launcherPid is not "" then
		try
			do shell script "kill " & launcherPid
		end try
	end if
	continue quit
end quit
