terraform {
  required_version = ">= 1.6.0"

  required_providers {
    vsphere = {
      source  = "hashicorp/vsphere"
      version = "~> 2.8"
    }
    proxmox = {
      source  = "bpg/proxmox"
      version = "~> 0.66"
    }
  }
}

provider "vsphere" {
  user                 = var.esxi_username
  password             = var.esxi_password
  vsphere_server       = var.esxi_host
  allow_unverified_ssl = var.allow_unverified_ssl
}

provider "proxmox" {
  endpoint = var.proxmox_api_url
  username = var.proxmox_username
  password = var.proxmox_password
  insecure = var.allow_unverified_ssl
}

# Étape 1 uniquement : aucun resource block ici.
# Les modules VM seront ajoutés dans une étape future.
