---
name: pzkpfw-install
description: >-
  Устанавливает PzKpfw — открытый редактор проектов .is2 — на компьютер
  пользователя: Windows (инсталлятор из GitHub releases), Arch Linux (пакет
  pacman), либо запуск из исходников; умеет проверять установку и удалять
  программу. Use when the user asks to install, update or remove PzKpfw,
  поставить/обновить/удалить PzKpfw или редактор .is2, или открыть файлы .is2.
metadata:
  author: mcwkrsk
  version: "1.0"
---

# Установка PzKpfw

PzKpfw — открытый редактор проектов формата `.is2` (Qt/PySide6):
https://github.com/mcwkrsk/PzKpfw. Установи программу на машину пользователя
одним из трёх способов. Перед началом уточни у пользователя ОС и способ.

## Windows

1. Скачай инсталлятор из последнего релиза (per-user, права админа не нужны):

   ```powershell
   $rel = Invoke-RestMethod 'https://api.github.com/repos/mcwkrsk/PzKpfw/releases/latest'
   $exe = ($rel.assets | Where-Object { $_.name -like 'PzKpfw-Setup-*.exe' }).browser_download_url
   Invoke-WebRequest $exe -OutFile "$env:TEMP\PzKpfw-Setup.exe"
   ```

2. Запусти установщик:
   - с окном: `Start-Process "$env:TEMP\PzKpfw-Setup.exe" -Wait`
   - тихо: добавь аргументы `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART`

3. Каталог установки: `%LOCALAPPDATA%\Programs\PzKpfw`
   (запуск — `runtime\pythonw.exe pzkpfw.pyw`, файл `.is2` ассоциируется сам).

## Arch Linux

1. Найди пакет `pzkpfw-*.pkg.tar.zst` в активах последнего релиза:

   ```sh
   curl -s https://api.github.com/repos/mcwkrsk/PzKpfw/releases/latest \
     | grep -o 'https[^"]*pkg\.tar\.zst'
   ```

   Если в свежих релизах пакета нет — собери сам:

   ```sh
   git clone https://github.com/mcwkrsk/PzKpfw.git
   cd PzKpfw/packaging/arch && makepkg -cf
   ```

2. Установи (нужен sudo — получи явное согласие пользователя):

   ```sh
   sudo pacman -U pzkpfw-*.pkg.tar.zst
   ```

3. Программа встанет в `/opt/pzkpfw`, launcher — `/usr/bin/pzkpfw`,
   зависимости (`python`, `pyside6`, `python-docx`, `python-pillow`, `tk`,
   `hicolor-icon-theme`) поставит pacman.

## Из исходников (любая ОС, Python 3.10+)

```sh
git clone https://github.com/mcwkrsk/PzKpfw.git
cd PzKpfw
python -m pip install -r requirements.txt
PYTHONPATH=src python -m is2_re.app
```

В Windows: `set PYTHONPATH=%CD%\src`, затем `py -3 -m is2_re.app`.

## Проверка

- Windows: `Test-Path "$env:LOCALAPPDATA\Programs\PzKpfw\pzkpfw-install.json"` → `True`.
- Arch: `pacman -Qi pzkpfw` и `command -v pzkpfw`.
- Исходники: команда запуска открывает окно Qt-интерфейса
  (`--classic` — классический интерфейс на Tkinter).

## Удаление

- Windows: запусти `%LOCALAPPDATA%\Programs\PzKpfw\unins000.exe`
  (тихо: с аргументами `/VERYSILENT /SUPPRESSMSGBOXES`).
- Arch: `sudo pacman -R pzkpfw`.
- Исходники: удали склонированный каталог.

## Грабли

- Windows-инсталлятор per-user (`PrivilegesRequired=lowest`): не проси
  админские права и не запускай от имени администратора.
- Инсталлятор сам скачает Qt-runtime (~50 МБ) и проверит его по контрольной
  сумме — это нормально, не прерывай.
- CI релизов публикует только Windows-артефакты; `.pkg.tar.zst` появляется в
  активах не всегда — см. «собери сам» выше.
- Не выполняй `sudo pacman -U/-R` без явного согласия пользователя.