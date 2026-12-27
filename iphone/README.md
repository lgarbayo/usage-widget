# Widget para iPhone

Un widget que enseña cuánto has gastado de los límites de hasta cuatro cuentas de IA: Claude, Codex, GitHub Copilot y Antigravity.

Es una copia de [igarbayo/UsageWidget](https://github.com/igarbayo/UsageWidget) (commit [`4419e3c`](https://github.com/igarbayo/UsageWidget/commit/4419e3ce417031397be57043d5fb725386b87ec7)). El código está sin cambios; aquí solo se ha adaptado este README. No usa T3 Code: lee cada cuenta por su lado, así que solo necesita que el servidor esté encendido.

![El widget en sus tres tamaños con dos y cuatro cuentas](../docs/iphone.png)

*Imagen simulada con datos de ejemplo.*

El reloj es la sesión actual, y el calendario, la semana o el mes. Debajo de cada cifra está la hora a la que se reinicia. El naranja empieza en el 70 % y el rojo en el 90 %.

## Cómo funciona

```mermaid
flowchart LR
  C[Claude, Codex y Copilot] -->|cada 15 minutos| S[usage.py en tu servidor]
  A[Antigravity] -->|a mano| S
  S --> J[usage.json en una carpeta secreta]
  J -->|HTTPS| W[Widget de Scriptable]
```

Las sesiones iniciadas se quedan en el servidor. El iPhone solo descarga un archivo de alrededor de 1 KB con nombres, porcentajes y horas de reinicio.

## Qué necesitas

**Una máquina siempre encendida**, con:
- Linux o macOS, Python 3.8 o posterior y cron. No hay que instalar paquetes de Python.
- Un servidor web que ya sirva una carpeta por HTTPS.
- La herramienta de línea de comandos de cada proveedor que uses, con la sesión iniciada (mira el apartado siguiente).

**Un iPhone** con iOS 17 o posterior y [Scriptable](https://apps.apple.com/app/id1405459188) 1.8 o posterior. El fondo transparente necesita iOS 27.2.

## Proveedores

| Proveedor | Cómo se lee | Estado |
|---|---|---|
| Claude | `claude -p /usage`, que no llama al modelo | Probado con cuentas reales |
| Codex | `codex app-server` | Probado con una cuenta real que solo tiene límite mensual |
| Copilot | API de facturación de GitHub | **Sin probar** con una cuenta real |
| Antigravity | Lo importas a mano | Formato de lectura probado |

**Claude.** Inicia sesión una vez por cuenta, cada una en su carpeta:

```bash
CLAUDE_CONFIG_DIR=~/.claude-trabajo claude
```

**Codex.** La carpeta tiene que existir antes de iniciar sesión:

```bash
mkdir -p ~/.codex-trabajo
CODEX_HOME=~/.codex-trabajo codex login --device-auth
```

**Copilot.** Crea un [token de permisos específicos](https://github.com/settings/personal-access-tokens/new) con el permiso de usuario **Plan: read**. GitHub da las peticiones gastadas, no un porcentaje, así que la instalación también pregunta cuántas peticiones al mes tiene tu plan.

**Antigravity.** Personal de Google dice que [consultarlo de forma automática no está soportado en los planes personales](https://discuss.ai.google.dev/t/203369) y supone un riesgo para la cuenta, así que este proyecto nunca lo hace. Cuando quieras actualizarlo, ejecuta esto en el ordenador donde lo usas:

```bash
agy -p /usage --output-format json | ssh tu@tu-servidor 'python3 ~/usage-widget/iphone/usage.py import "Google"'
```

`Google` es el nombre que le pusiste a la cuenta. En Git Bash para Windows, pon `MSYS_NO_PATHCONV=1` delante de `agy`. Si no, `/usage` se convierte en una ruta y se envía al modelo como una pregunta.

## Instalación

En el servidor:

```bash
git clone https://github.com/lgarbayo/usage-widget.git ~/usage-widget
cd ~/usage-widget/iphone
python3 configure.py
```

Pregunta las cuentas, la carpeta y su dirección pública. Después hace una primera lectura, añade una línea a tu crontab y escribe un enlace. Ábrelo en el iPhone y sigue los pasos: la página y el script ya llevan tus datos.

Cron ejecuta el lector desde esta carpeta. Si la mueves, cambia la ruta con `crontab -e`.

Las preguntas salen en inglés; el widget y la página, en el idioma que elijas.

Si usas Caddy, con esto basta para servir la carpeta:

```
archivos.example.com {
    root * /srv/archivos
    file_server
}
```

No actives el listado de carpetas (`browse`): el nombre de la carpeta es lo que mantiene privado el enlace.

## Cambiar cosas

Todo está en `~/.config/usage-widget/config.json`:

```json
{
  "language": "es",
  "accounts": [
    { "name": "Trabajo", "provider": "claude", "home": "~/.claude-trabajo" },
    { "name": "Codex", "provider": "codex", "home": "~/.codex-trabajo" },
    { "name": "Copilot", "provider": "copilot", "username": "octocat", "quota": 300,
      "token_file": "~/.config/usage-widget/copilot-3.token" }
  ],
  "output_dir": "/srv/archivos/SECRETO",
  "url": "https://archivos.example.com/SECRETO/"
}
```

- Los cambios en las cuentas llegan al iPhone tras la siguiente lectura.
- Si cambias el idioma o la dirección, ejecuta `python3 configure.py --generate` y vuelve a copiar el script.
- Para ver solo algunas cuentas en un widget, escribe sus nombres en su campo *Parameter*, por ejemplo `Trabajo, Codex`.

## Privacidad

Quien tenga el enlace puede ver los nombres de tus cuentas y sus porcentajes, así que no lo compartas. Los tokens y las sesiones se quedan en el servidor y nunca se escriben en la carpeta pública.

## Si algo falla

| Qué ves | Qué hacer |
|---|---|
| Una nube tachada | La lectura tiene más de una hora. Mira `~/.config/usage-widget/last-error.log` |
| Una raya en vez de una cifra | Todavía no hay lectura, o la última es demasiado antigua para fiarse |
| Sin conexión | Abre `usage.json` en tu enlace. Si no carga, revisa el servidor web |
| Actualiza Scriptable | Los anillos necesitan la versión 1.8 o posterior |
| Funciona a mano pero no con cron | Ejecuta `python3 usage.py` y comprueba que la herramienta del proveedor está en `~/.local/bin` o `/usr/local/bin` |

iOS decide cuándo se actualiza un widget. Puede tardar más de 15 minutos.

## Pruebas

```bash
python3 -m unittest discover -s tests
```

**Probado**
- En un iPhone 13 con iOS 27.2.1 y un servidor real: la versión anterior de la que sale este proyecto, con dos cuentas de Claude, el widget mediano y fondo liso.
- La instalación completa, en un contenedor Linux limpio con Python 3.12 y una imitación del comando `claude`.
- El lector con cuentas reales de Claude, en Windows y en Linux, y con una de Codex, en Linux. En Windows solo funciona el lector; para la instalación, usa WSL.

**Todavía sin probar**
- Esta versión del widget en un iPhone. Los demás tamaños, otros números de cuentas, la pantalla de bloqueo y el fondo transparente solo se han simulado.
- `configure.py` en un servidor real.
- Codex con límites de sesión y semanal, Copilot con una cuenta real, el comando de Antigravity por SSH, macOS y las versiones de Python anteriores a la 3.12.

## Licencia

[MIT](LICENSE), de Ignacio Garbayo. Este proyecto no tiene relación con Anthropic, OpenAI, GitHub, Google ni Apple. Las dudas y los fallos del widget, en los [Issues del original](https://github.com/igarbayo/UsageWidget/issues).
