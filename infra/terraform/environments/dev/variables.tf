variable "allow_unverified_ssl" {
  description = "Autorise les certificats auto-signés pour les labs locaux."
  type        = bool
  default     = true
}

variable "esxi_host" {
  description = "Adresse IP ou FQDN du serveur ESXi/vSphere."
  type        = string
  default     = ""
}

variable "esxi_username" {
  description = "Utilisateur ESXi/vSphere."
  type        = string
  default     = ""
  sensitive   = true
}

variable "esxi_password" {
  description = "Mot de passe ESXi/vSphere."
  type        = string
  default     = ""
  sensitive   = true
}

variable "esxi_datacenter" {
  description = "Nom du datacenter vSphere, optionnel pour ESXi standalone."
  type        = string
  default     = ""
}

variable "proxmox_api_url" {
  description = "URL API Proxmox, par exemple https://proxmox.local:8006/api2/json."
  type        = string
  default     = ""
}

variable "proxmox_username" {
  description = "Utilisateur Proxmox."
  type        = string
  default     = ""
  sensitive   = true
}

variable "proxmox_password" {
  description = "Mot de passe Proxmox."
  type        = string
  default     = ""
  sensitive   = true
}

variable "proxmox_node" {
  description = "Node Proxmox cible."
  type        = string
  default     = ""
}
