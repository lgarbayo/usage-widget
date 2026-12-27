# Usage Widget

Mini app para la bandeja del sistema que muestra el uso de todas las cuentas conectadas a T3 Code (Claude, Antigravity, etc.) en un solo sitio. Funciona en Windows, Linux y macOS. También hay un [widget para iPhone](#widget-para-iphone), que va por separado.

| Windows | macOS | Linux |
| :---: | :---: | :---: |
| <img src="docs/windows.png" width="270" alt="Panel en Windows: una barra de uso por cada límite, encima de la barra de tareas"> | <img src="docs/macos.png" width="270" alt="Panel en macOS, desplegado desde el icono de la barra de menús"> | <img src="docs/linux.png" width="270" alt="Panel en Linux (GNOME), debajo del icono de la bandeja"> |

<sub>Las cuentas y los porcentajes de las capturas son inventados.</sub>

## Qué hace

- **Icono en la bandeja** (en Mac, en la barra de menús): muestra el porcentaje más alto de todas las cuentas. Verde (<70%), amarillo (70–89%), rojo (≥90%), gris si T3 Code está cerrado.
- **Al pasar el ratón**: resumen de una línea por cuenta (`Claude-74: 0% ses. · 17% sem.`).
- **Al hacer clic**: panel con una barra por cada límite (sesión, semanal…) y cuánto falta para el reinicio.
- **Notificaciones** al pasar del 80% y del 95% (una vez por ventana de uso).
- **Clic derecho**: Actualizar ahora · Iniciar con Windows / con la sesión · Salir.
- Se actualiza cada minuto.

## Instalar

En los tres sistemas hace falta T3 Code abierto, con "acceso al uso" activado en cada cuenta.

### Windows

Requiere .NET Framework 4.x (viene con Windows). Ejecuta `build.cmd`, que usa el compilador de C# incluido en .NET Framework, y haz doble clic en el `T3UsageTray.exe` que genera.

### Linux

No hay que compilar nada, solo ejecutarlo:

```sh
./linux/t3_usage_tray.py &
```

Usa el Python del sistema (3.9 o posterior) con GTK 3 y Cairo, que muchos escritorios ya traen. Si faltan:

| Distribución | Paquetes |
| --- | --- |
| Arch, Manjaro | `sudo pacman -S python-gobject python-cairo gtk3` |
| Debian, Ubuntu | `sudo apt install python3-gi python3-cairo gir1.2-gtk-3.0` |
| Fedora | `sudo dnf install python3-gobject python3-cairo gtk3` |

**En GNOME** la bandeja la pone la extensión [AppIndicator and KStatusNotifierItem Support](https://extensions.gnome.org/extension/615/appindicator-support/) (Ubuntu y Manjaro ya la incluyen), y se comporta algo distinto: un clic abre el menú, que por eso enseña también el uso; el panel se abre con doble clic, con el botón central o pulsando cualquier cuenta. No hay resumen al pasar el ratón.

<img src="docs/linux-menu-gnome.png" width="390" alt="Menú en GNOME, con el uso de cada cuenta y las opciones de la app">

Si mueves el fichero de sitio, desactiva y vuelve a activar **Iniciar con la sesión**.

### macOS

Requiere macOS 12 o posterior y las Command Line Tools de Xcode (`xcode-select --install`).

```sh
./macos/build.sh
open macos/T3UsageTray.app
```

Puedes mover `T3UsageTray.app` a Aplicaciones; hazlo antes de activar **Iniciar con la sesión**. La primera vez macOS pide permiso para las notificaciones.

## Widget para iPhone

<img src="docs/iphone.png" width="560" alt="El widget en sus tres tamaños, con dos y con cuatro cuentas">

<sub>Imagen simulada con datos de ejemplo.</sub>

Enseña en la pantalla de inicio o de bloqueo el uso de hasta cuatro cuentas de Claude, Codex, GitHub Copilot y Antigravity. No depende de T3 Code ni de la app de bandeja. Necesita:

- Un iPhone con iOS 17 o posterior y la app gratuita [Scriptable](https://apps.apple.com/app/id1405459188).
- Una máquina siempre encendida (Linux o macOS) que lea las cuentas cada 15 minutos y sirva el resultado por HTTPS.

En esa máquina:

```sh
cd iphone
python3 configure.py
```

Al terminar escribe un enlace: ábrelo en el iPhone y sigue los pasos. Los requisitos de cada proveedor y qué hacer si algo falla están en [iphone/README.md](iphone/README.md).

Es el proyecto [UsageWidget](https://github.com/igarbayo/UsageWidget) de igarbayo, con licencia [MIT](iphone/LICENSE).

## Cómo obtiene los datos

Esto vale para la app de bandeja; el widget de iPhone [lee las cuentas de otra forma](iphone/README.md#cómo-funciona).

Lee las mismas cifras que T3 Code ya recoge, pidiéndoselas a su servidor local (`127.0.0.1:3773`) por WebSocket (`server.getConfig`). Para ello crea con la CLI de T3 Code (`t3 auth session issue`) un token de **solo lectura** (`orchestration:read`) llamado "Bandeja de uso", válido un año, y lo guarda en:

- Windows: `%APPDATA%\T3UsageTray\token.txt`
- Linux: `~/.config/t3-usage-tray/token.txt`
- macOS: `~/Library/Application Support/T3UsageTray/token.txt`

Si caduca, pide otro automáticamente.

> Usa funciones internas de T3 Code, no una API pública. Si una actualización las cambia, el icono mostrará "error" y habrá que ajustar el código, que está repetido en las tres versiones: `T3UsageTray.cs`, `linux/t3_usage_tray.py` y `macos/T3Client.swift`.

## Desarrollo

Las versiones de Linux y macOS aceptan `--print`, que escribe el uso en la terminal y termina. `tests/test_client.py` lo aprovecha para probarlas contra un T3 Code simulado:

```sh
python3 tests/test_client.py linux/t3_usage_tray.py
python3 tests/test_client.py macos/T3UsageTray.app/Contents/MacOS/T3UsageTray
```

El widget de iPhone tiene sus propias pruebas:

```sh
python3 -m unittest discover -s iphone/tests
```
