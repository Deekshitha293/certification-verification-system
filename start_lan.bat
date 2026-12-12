@echo off
rem Same as start.bat, but other computers on this (trusted!) network can connect.
cd /d "%~dp0"
call "%~dp0start.bat" --lan
