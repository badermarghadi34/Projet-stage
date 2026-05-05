output "environment" {
  description = "Nom de l'environnement Terraform préparé."
  value       = "dev"
}

output "vm_creation_enabled" {
  description = "Aucune création de VM dans l'étape 1."
  value       = false
}
