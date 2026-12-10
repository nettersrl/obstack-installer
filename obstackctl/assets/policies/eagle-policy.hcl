# Scope the Eagle service to its dedicated KV v2 mount only.
path "eagle/data/*" { capabilities = ["create", "read", "update", "delete"] }
path "eagle/metadata/*" { capabilities = ["read", "list", "delete"] }
path "eagle/delete/*" { capabilities = ["update"] }
path "eagle/destroy/*" { capabilities = ["update"] }
# Operators provision telemetry credentials; Eagle only resolves them.
path "eagle/data/telemetry/*" { capabilities = ["read"] }
path "eagle/metadata/telemetry/*" { capabilities = ["read", "list"] }
path "eagle/delete/telemetry/*" { capabilities = ["deny"] }
path "eagle/destroy/telemetry/*" { capabilities = ["deny"] }
