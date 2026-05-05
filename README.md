# AFPA Lab Manager

Application FastAPI pour gérer progressivement des labs informatiques AFPA.

## Périmètre actuel

- Login simple formateur
- Dashboard formateur
- Menu Providers
- Ajout et liste de providers `esxi` / `proxmox`
- Page détail d'un provider
- Test de connexion ESXi avec `pyVmomi`
- CRUD labs
- Création de VM dans un lab depuis un template ESXi
- Création de VM depuis ISO ESXi
- Préparation puis conversion d'une VM en template ESXi depuis le site
- Accès stagiaire aux VM via Apache Guacamole
- Liste des VM et statut de création
- Structure Terraform préparatoire uniquement

Cette étape ne fait pas de VLAN, pas de RBAC complexe, pas de chiffrement avancé et pas de WebSocket custom.

## Installation

Créer l'environnement Python :

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Créer le fichier d'environnement :

```bash
cp .env.example .env
```

Variables importantes dans `.env` :

```env
DATABASE_URL=postgresql+psycopg://afpa:afpa@127.0.0.1:5432/afpa_lab_manager
TRAINER_USERNAME=admin@afpa.local
TRAINER_PASSWORD=afpa1234
SECRET_KEY=change-me-in-dev
```

## Lancement PostgreSQL

```bash
docker compose up -d postgres
```

Vérifier que PostgreSQL répond :

```bash
docker compose ps
```

## Lancement FastAPI

```bash
.venv/bin/uvicorn app.main:app --reload
```

Ouvrir ensuite :

```text
http://127.0.0.1:8000/login
```

Identifiants par défaut :

```text
admin@afpa.local
afpa1234
```

Compte stagiaire par défaut :

```text
stagiaire
afpa
```

## Commandes exactes pour tester

Installer et démarrer :

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
docker compose up -d postgres
.venv/bin/uvicorn app.main:app --reload
```

Tester rapidement que l'application se charge :

```bash
curl -I http://127.0.0.1:8000/login
```

## Exemple de création provider ESXi

Depuis l'interface :

1. Se connecter sur `http://127.0.0.1:8000/login`
2. Aller dans `Providers`
3. Cliquer sur `Ajouter un provider`
4. Saisir par exemple :

```text
Nom: ESXi Salle 1
Type: esxi
Host: 192.168.1.10
Port: 443
Utilisateur: root
Mot de passe: votre-mot-de-passe-esxi
Datacenter: laisser vide pour ESXi standalone
Node Proxmox: laisser vide
```

Le mot de passe est stocké en clair pour cette étape, mais il n'est jamais affiché dans l'interface. Une évolution future devra le chiffrer côté base de données.

## Exemple de test de connexion ESXi

Depuis la page détail du provider, cliquer sur `Tester la connexion`.

Résultat attendu si les identifiants et le host sont corrects :

```text
Connexion réussie à ESXi (...)
```

En cas d'erreur, l'interface affiche un message clair renvoyé par la tentative `pyVmomi`, et le statut du provider passe à `failed`.

## Exemple de création lab

Depuis l'interface :

1. Aller dans `Labs`
2. Cliquer sur `Créer un lab`
3. Saisir par exemple :

```text
Nom: Lab Linux initiation
Description: Découverte SSH et administration de base
```

Le détail du lab affiche ensuite la liste des VM associées.

## Exemple de création VM depuis template ESXi

Pré-requis :

- Un provider ESXi existant et testé
- Un template déjà présent sur ESXi
- Un datastore existant
- Un réseau existant

Depuis le détail du lab :

1. Cliquer sur `Créer une VM`
2. Saisir par exemple :

```text
Nom VM: lab-linux-01
Provider ESXi: ESXi Salle 1
Template: tpl-debian-12
Datastore: datastore1
Réseau: VM Network
CPU: 1
RAM MB: 2048
IP: 10.99.99.101
Gateway: 10.99.99.1
DNS: 1.1.1.1
OS: linux
Type d'accès futur: ssh
Utilisateur VM: stagiaire
Mot de passe VM: mot-de-passe-temporaire
```

Au clic sur `Créer la VM`, l'application :

1. Enregistre la machine en statut `creating`
2. Vérifie le template, le datastore et le réseau ESXi
3. Lance `CloneVM_Task` via `pyVmomi`
4. Passe la VM en statut `running` si le clone réussit
5. Passe la VM en statut `error` avec logs clairs si ESXi renvoie une erreur
6. Tente un fallback `ovftool` si `CloneVM_Task` échoue

Les champs IP, gateway et DNS sont stockés en base. Ils sont aussi transmis en `guestinfo.afpa.*` pour les templates capables de les consommer, mais aucune configuration réseau avancée n'est faite dans cette étape.

## Commande pour tester la création VM

Avec le serveur FastAPI lancé, le test réel se fait depuis l'interface :

```text
http://127.0.0.1:8000/trainer/labs
```

Pour vérifier les routes principales sans créer de VM réelle :

```bash
curl -s -c /tmp/afpa-cookies.txt -b /tmp/afpa-cookies.txt \
  -L -d 'username=admin@afpa.local&password=afpa1234' \
  http://127.0.0.1:8000/login

curl -s -c /tmp/afpa-cookies.txt -b /tmp/afpa-cookies.txt \
  -L -d 'name=Lab%20Test&description=Validation' \
  http://127.0.0.1:8000/trainer/labs
```

La création VM déclenche une action ESXi réelle. Utilisez-la seulement avec un template, un datastore et un réseau valides.

## Exemple de création VM depuis ISO

Depuis le détail du lab, cliquer sur `Créer une VM`, puis choisir :

```text
Mode de création: Depuis ISO
Nom VM: install-debian-template
Datastore: datastore1
Réseau: VM Network
ISO datastore path: [datastore1] iso/debian-12.iso
CPU: 2
RAM MB: 4096
Disque GB: 30
OS: linux
Type d'accès futur: ssh
Utilisateur VM: stagiaire
Mot de passe VM: mot-de-passe-temporaire
```

L'application crée une VM vide, ajoute un disque, une carte réseau, monte l'ISO et démarre la VM. L'installation de l'OS reste manuelle depuis ESXi tant que Guacamole ou une console web ne sont pas intégrés.

## Créer un template depuis le site

Flux recommandé :

1. Créer une VM avec `Mode de création: Depuis ISO`
2. Cocher `Préparer cette VM comme futur template`
3. Installer l'OS depuis la console ESXi
4. Éteindre la VM dans ESXi
5. Revenir sur le détail du lab
6. Cliquer sur `Convertir en template`

La conversion utilise `pyVmomi` avec `MarkAsTemplate` quand ESXi le supporte. Sur certains ESXi standalone, cette opération renvoie `The operation is not supported on the object.` Dans ce cas, AFPA Lab Manager marque quand même la VM éteinte comme `template applicatif` et permet de l'utiliser comme VM modèle pour les prochains clones.

Pour cloner depuis une VM modèle non convertie officiellement par ESXi, la VM source doit rester éteinte.

## Logs d'erreur ESXi

En cas d'erreur, le détail du lab affiche la colonne `Erreur` pour chaque VM en statut `error`.

Exemples d'erreurs possibles :

```text
Template ESXi introuvable : tpl-debian-12
Datastore ESXi introuvable : datastore1
Réseau ESXi introuvable : VM Network
CloneVM_Task a échoué : ...
Fallback ovftool : ovftool introuvable sur le serveur FastAPI.
```

## Modifier ou supprimer une VM

Depuis le détail d'un lab :

- `Modifier` permet de changer les métadonnées stockées dans AFPA Lab Manager : IP, gateway, DNS, OS, type d'accès futur, utilisateur et mot de passe.
- `Supprimer` éteint la VM si nécessaire, lance sa suppression sur ESXi, puis retire l'entrée de l'inventaire si ESXi confirme la suppression.

Par sécurité, les templates ne proposent pas la suppression depuis le tableau.

## Guacamole

Étape 3 ajoute Apache Guacamole pour ouvrir les VM depuis le navigateur.

Variables `.env` :

```env
GUACAMOLE_BASE_URL=http://10.20.57.2:8080/guacamole/api
GUACAMOLE_WEB_URL=http://10.20.57.2:8080/guacamole
GUACAMOLE_USERNAME=guacadmin
GUACAMOLE_PASSWORD=guacadmin
GUACAMOLE_DATASOURCE=mysql
```

Initialiser le schéma MySQL Guacamole :

```bash
./scripts/init_guacamole_db.sh
```

Démarrer Guacamole :

```bash
docker compose -f docker-compose.guacamole.yml up -d
```

Interface Guacamole :

```text
http://10.20.57.2:8080/guacamole
```

Identifiants Guacamole par défaut :

```text
guacadmin
guacadmin
```

## Accès stagiaire

Un compte stagiaire par défaut est créé au démarrage :

```text
stagiaire / afpa
```

Quand un lab est créé, les stagiaires existants sont assignés automatiquement. Depuis le détail d'un lab, le formateur peut aussi assigner un stagiaire.

Pages stagiaire :

```text
/student/dashboard
/student/labs
/student/lab/{id}
```

Quand une VM possède une IP :

- Linux crée une connexion Guacamole SSH sur le port `22`
- Windows crée une connexion Guacamole RDP sur le port `3389`

Pour éviter une configuration manuelle dans les VM Linux, AFPA Lab Manager injecte aussi une configuration cloud-init via les clés VMware `guestinfo.*` lors du clonage depuis template :

- création de l'utilisateur VM
- mot de passe
- activation SSH par mot de passe
- installation/démarrage `openssh-server`

Pré-requis côté template Linux : `cloud-init` doit être installé et configuré avec la datasource VMware/guestinfo. Sans template compatible cloud-init, une VM installée depuis ISO ne peut pas deviner seule qu'elle doit installer SSH.

Le bouton `Ouvrir la console` redirige vers :

```text
/guacamole/#/client/<connection_id_encoded>
```

Si Guacamole est indisponible au moment de la création VM, la VM reste créée et un message indique que la connexion Guacamole n'a pas encore été créée. Modifier la VM plus tard relance la synchronisation Guacamole.

## Terraform

La structure Terraform est présente dans `infra/terraform`, mais elle ne crée rien dans cette étape.

```text
infra/terraform/
  providers/
    esxi/
    proxmox/
  modules/
  environments/
    dev/
```

Le dossier `environments/dev` prépare les variables sensibles et les blocs provider pour une intégration future avec FastAPI. Ne renseignez pas de secrets dans les fichiers versionnés ; partez de `terraform.tfvars.example` en local.
