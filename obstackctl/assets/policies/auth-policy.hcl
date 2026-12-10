path "obstack-auth/data/deployments/eagle/smtp" {
  capabilities = ["read"]
}
# KV v2 mount is provisioned by the operator, never by the service.
path "obstack-auth/data/deployments/eaglesre/*" {
  capabilities = ["read"]
}
path "obstack-auth/data/chat-proofs/*" {
  capabilities = ["create", "read", "update"]
}
path "obstack-auth/metadata/chat-proofs/*" {
  capabilities = ["delete"]
}
path "obstack-auth/data/signing/*" {
  capabilities = ["create", "read", "update"]
}
path "obstack-auth/data/services" {
  capabilities = ["read"]
}
path "obstack-auth/data/bootstrap" {
  capabilities = ["read"]
}
path "obstack-auth/data/providers/*" {
  capabilities = ["read"]
}
path "obstack-auth/data/signed-webhooks/*" {
  capabilities = ["create", "read", "update"]
}
path "obstack-auth/metadata/signed-webhooks/*" {
  capabilities = ["delete"]
}
path "obstack-auth/data/oauth-apps/*" {
  capabilities = ["create", "read", "update"]
}
path "obstack-auth/metadata/oauth-apps/*" {
  capabilities = ["delete"]
}
path "obstack-auth/data/integration-credentials/*" {
  capabilities = ["create", "read", "update"]
}
path "obstack-auth/metadata/integration-credentials/*" {
  capabilities = ["delete"]
}
path "obstack-auth/data/oauth-flows/*" {
  capabilities = ["create", "read", "update"]
}
path "obstack-auth/metadata/oauth-flows/*" {
  capabilities = ["delete"]
}
path "obstack-auth/data/git-credentials/*" {
  capabilities = ["create", "read", "update"]
}
path "obstack-auth/metadata/git-credentials/*" {
  capabilities = ["delete"]
}

path "obstack-auth/data/managed-git/*" {
  capabilities = ["create", "read", "update"]
}
path "obstack-auth/metadata/managed-git/*" {
  capabilities = ["delete"]
}

path "obstack-auth/data/sre-providers/*" {
  capabilities = ["create", "read", "update"]
}
path "obstack-auth/metadata/sre-providers/*" {
  capabilities = ["delete"]
}

path "obstack-auth/data/companion/*" {
  capabilities = ["create", "read", "update"]
}
path "obstack-auth/metadata/companion/*" {
  capabilities = ["delete"]
}

path "obstack-auth/data/notifications/*" {
  capabilities = ["create", "read", "update"]
}
path "obstack-auth/metadata/notifications/*" {
  capabilities = ["delete"]
}
