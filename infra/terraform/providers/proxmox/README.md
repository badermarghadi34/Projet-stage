# Provider Proxmox

Préparation Terraform pour une future étape de création de VM sur Proxmox.

Dans l'étape 1, ce dossier ne crée aucune ressource. Les informations sensibles doivent être fournies via des variables sensibles ou des fichiers `*.tfvars` locaux non versionnés.

Variables prévues :

- `proxmox_api_url`
- `proxmox_username`
- `proxmox_password`
- `proxmox_node`

L'implémentation applicative Proxmox est seulement préparée dans cette étape.
