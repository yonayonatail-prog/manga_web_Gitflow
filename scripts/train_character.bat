@echo off
cd /d "%~dp0\.."
set CHAR_ID=%1
if "%CHAR_ID%"=="" set CHAR_ID=mio

echo ========================================================
echo  Manga Gitflow: Local Character LoRA Trainer
echo  Character: %CHAR_ID%
echo  Target GPU: NVIDIA GeForce RTX 5060 Ti
echo ========================================================

python scripts/train_character_lora.py --character %CHAR_ID% --steps 600 --rank 16 --resolution 768
pause
