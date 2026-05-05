# Provider ESXi

Préparation Terraform pour une future étape de création de VM sur ESXi.

Dans l'étape 1, ce dossier ne crée aucune ressource. Les informations sensibles doivent être fournies via des variables sensibles ou des fichiers `*.tfvars` locaux non versionnés.

Variables prévues :

- `esxi_host`
- `esxi_username`
- `esxi_password`
- `esxi_datacenter`

L'intégration FastAPI future devra générer ou fournir ces valeurs sans écrire de mot de passe en dur dans le code Terraform versionné.
