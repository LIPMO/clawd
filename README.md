# 🦀 Clawd

**Clawd** est un petit agent qui vit sur ton PC Windows. Il **se balade** dans tes dossiers et te raconte ce qu'il y trouve, et tu le **pilotes depuis n'importe quel navigateur** via son interface web sur le **port 9090**.

```
http://<ip-du-pc>:9090
```

## Ce que Clawd sait faire

| Onglet | Ce que ça fait |
|---|---|
| **Tableau de bord** | CPU et RAM en direct (graphiques), disques, batterie, uptime, adresses IP. Actions rapides : verrouiller, message à l'écran, veille, redémarrer, éteindre (avec 30 s pour annuler). |
| **Explorateur** | Parcourir tous les lecteurs, raccourcis (Bureau, Documents, Téléchargements…), recherche par nom, aperçu (texte, images, vidéos, audio, PDF), modifier un fichier texte, télécharger, envoyer des fichiers (glisser plusieurs fichiers), créer, renommer, supprimer, ouvrir un fichier sur le PC. |
| **Balade** | Clawd part se promener dans les dossiers : **balade aléatoire** (un dossier à la fois, à la vitesse choisie, avec un carnet de route) ou **exploration complète** (statistiques : types de fichiers, plus gros fichiers, fichiers modifiés récemment). Un clic sur un lieu l'ouvre dans l'explorateur. |
| **Processus** | Liste triable et filtrable, mémoire et CPU par processus, arrêt d'un processus. |
| **Terminal** | PowerShell ou cmd à distance, avec historique (↑/↓) et `cd` qui persiste. |
| **Écran** | Capture de l'écran (tous les moniteurs), mode « en direct », **contrôle de la souris** en cliquant sur l'image (clic, double-clic, clic droit), envoi de texte et de raccourcis (Entrée, Alt+Tab, Win+D, Ctrl+C/V…). |
| **Journal** | Historique de toutes les actions faites via l'interface (avec l'adresse IP), changement du jeton d'accès. |

## Installation sur Windows

1. **Installer Python 3.9 ou plus récent** (une seule fois) :
   ```bash
   winget install Python.Python.3.12
   ```
   ou depuis <https://www.python.org/downloads/> en cochant *Add python.exe to PATH*.
2. **Copier le dossier `clawd`** sur le PC (`git clone` ou télécharger le ZIP).
3. Choisir un mode de lancement :
   - **Essai rapide** : double-cliquer sur **`Clawd.bat`**. Une console s'ouvre avec l'adresse et le jeton.
   - **Installation permanente** : double-cliquer sur **`Installer-Clawd.bat`** (accepter la demande administrateur). Le script :
     - installe `psutil` et `Pillow` (optionnels, pour plus de précision et des captures plus rapides) ;
     - ouvre le port 9090 dans le pare-feu, **uniquement pour les réseaux privés** ;
     - crée une tâche planifiée **« Clawd »** qui démarre l'agent sans fenêtre à chaque ouverture de session ;
     - affiche l'adresse et le jeton, puis ouvre l'interface.
4. Pour tout retirer : **`Desinstaller-Clawd.bat`**.

> Clawd doit tourner **dans la session de l'utilisateur** (c'est ce que fait la tâche planifiée), pas comme service Windows, sinon la capture d'écran et le contrôle de la souris ne marchent pas.

### Version .exe (sans Python sur le PC cible)

Sur un PC qui a Python, `build_exe.bat` produit **`dist\Clawd.exe`** (un seul fichier, sans console). Copie-le où tu veux : au premier lancement il crée `config.json` et `clawd.log` à côté de lui ; le jeton est dans `config.json`. Pour qu'il démarre tout seul, mets un raccourci vers `Clawd.exe` dans `shell:startup`.

## Se connecter

Au démarrage, Clawd affiche des liens du type :

```
http://192.168.1.42:9090/#token=XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX
```

Ouvre ce lien depuis ton téléphone ou un autre PC **du même réseau** : le jeton est retenu par le navigateur. Sinon, saisis le jeton à la main sur la page de connexion. Pour retrouver le jeton :

```bash
py -3 run_clawd.py --show-token
```

## Configuration (`config.json`)

Créé automatiquement au premier lancement, à côté de l'agent :

```json
{
  "name": "PC-SALON",
  "host": "0.0.0.0",
  "port": 9090,
  "token": "…",
  "allow_exec": true,
  "allow_write": true,
  "allow_control": true
}
```

| Clé | Rôle |
|---|---|
| `name` | Nom affiché dans l'interface (par défaut : nom du PC). |
| `host` | `0.0.0.0` = accessible depuis le réseau local ; `127.0.0.1` = depuis ce PC uniquement. |
| `port` | Port de l'interface (9090). |
| `token` | Jeton d'accès. Change-le avec `--new-token` ou depuis l'onglet *Journal*. |
| `allow_exec` | `false` désactive le terminal. |
| `allow_write` | `false` interdit envoi, modification, renommage et suppression de fichiers. |
| `allow_control` | `false` désactive écran, souris, clavier, processus, alimentation et messages. |

Options en ligne de commande : `--port 9191`, `--host 127.0.0.1`, `--show-token`, `--new-token`, `-v` (journal détaillé). Le chemin du fichier de config peut aussi être forcé avec la variable d'environnement `CLAWD_CONFIG`.

## Sécurité : à lire

Clawd donne **le contrôle complet du PC** à quiconque possède le jeton.

- Le jeton est long et aléatoire ; après 10 essais ratés, une adresse IP est bloquée 5 minutes.
- La connexion est en **HTTP simple** : utilise Clawd sur ton **réseau local de confiance** uniquement. **N'ouvre jamais le port 9090 sur ta box Internet.** Pour un accès à distance, passe par un VPN (Tailscale, WireGuard…).
- Toutes les actions sont tracées dans l'onglet *Journal* et dans `clawd.log`.
- Désactive ce dont tu n'as pas besoin avec les options `allow_*`.

## Développement

Python standard uniquement (`psutil` et `Pillow` sont optionnels). L'agent tourne aussi sous Linux pour le développement : les fonctions propres à Windows (souris, clavier, alimentation, messages) y renvoient « disponible uniquement sous Windows ».

```bash
python3 -m clawd --port 9090      # lancer
python3 -m unittest -v            # tests
```

```
clawd/
  server.py    serveur HTTP + routes de l'API
  sysinfo.py   CPU, mémoire, disques, batterie, processus
  files.py     explorateur de fichiers et recherche
  wander.py    la balade et l'exploration
  control.py   terminal, capture d'écran, souris/clavier, alimentation
  config.py    config.json
web/           interface (HTML/CSS/JS sans dépendance)
scripts/       installation / désinstallation Windows
```
