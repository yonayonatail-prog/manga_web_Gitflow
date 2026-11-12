@echo off
cd /d "%~dp0\.."
echo ========================================================
echo  Manga Gitflow: Local Character LoRA Trainer (mio)
echo  Target GPU: NVIDIA GeForce RTX 5060 Ti
echo ========================================================
python scripts/train_character_lora.py --character mio --steps 600 --rank 16 --resolution 768
pause
