targetScope = 'resourceGroup'

@description('Azure region for all resources (defaults to the target Resource Group location).')
param location string = resourceGroup().location

@description('Short alphanumeric prefix for resource names.')
@minLength(3)
@maxLength(12)
param namePrefix string = 'fabrikam'

@description('Whether to deploy Container Apps (set false on initial ACR/RBAC bootstrap pass before images exist).')
param deployContainerApps bool = true

@description('Full container image reference for the FastAPI backend (e.g. <acr>.azurecr.io/backend:<sha>).')
param backendImage string = ''

@description('Full container image reference for the Next.js frontend (e.g. <acr>.azurecr.io/frontend:<sha>).')
param frontendImage string = ''

@description('Provisioned Azure OpenAI /responses endpoint URL (e.g. https://<resource>.openai.azure.com/openai/v1/).')
param azureOpenAiEndpoint string

@secure()
@description('Provisioned Azure OpenAI API key stored in Key Vault.')
param azureOpenAiApiKey string

@description('Provisioned Azure OpenAI deployment name.')
param azureOpenAiDeployment string = 'EliasAires-EKQ7'

@description('Provisioned Azure OpenAI TPM quota for the backend token bucket.')
param openAiTpmLimit int = 10000

@description('PostgreSQL Flexible Server administrator username.')
param postgresAdminUser string = 'fabrikamadmin'

@secure()
@description('PostgreSQL Flexible Server administrator password stored in Key Vault as part of DATABASE_URL.')
param postgresAdminPassword string

@description('PostgreSQL application database name.')
param postgresDbName string = 'fabrikam'

@secure()
@description('HMAC signing secret for HttpOnly session cookies stored in Key Vault.')
param sessionSecret string

@secure()
@description('Non-default password for seeded Consultant accounts stored in Key Vault (must be distinct from Manager and PostgreSQL passwords).')
@minLength(8)
param seedConsultantPassword string

@secure()
@description('Non-default password for the seeded Manager account stored in Key Vault (must be distinct from Consultant and PostgreSQL passwords).')
@minLength(8)
param seedManagerPassword string

// Built-in Azure RBAC Role Definition IDs
var acrPullRoleId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  '7f951dda-4ed3-4680-a7ca-43fe172d538d'
)
var keyVaultSecretsUserRoleId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  '4633458b-17de-408a-b874-0445c86b69e6'
)
var storageBlobDataContributorRoleId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
)

var uniqueSuffix = take(uniqueString(resourceGroup().id), 8)
var cleanPrefix = toLower(replace(namePrefix, '-', ''))

var acrName = take('${cleanPrefix}acr${uniqueSuffix}', 50)
var storageAccountName = take('${cleanPrefix}st${uniqueSuffix}', 24)
var keyVaultName = take('${cleanPrefix}-kv-${uniqueSuffix}', 24)
var postgresServerName = take('${cleanPrefix}-pg-${uniqueSuffix}', 63)
var logAnalyticsName = '${cleanPrefix}-law-${uniqueSuffix}'
var appInsightsName = '${cleanPrefix}-appi-${uniqueSuffix}'
var containerAppsEnvName = '${cleanPrefix}-cae-${uniqueSuffix}'
var uamiFrontendName = '${cleanPrefix}-uami-fe-${uniqueSuffix}'
var uamiBackendName = '${cleanPrefix}-uami-be-${uniqueSuffix}'
var backendAppName = '${cleanPrefix}-backend'
var frontendAppName = '${cleanPrefix}-frontend'
var blobContainerName = 'fabrikam-files'

var effectiveBackendImage = !empty(backendImage)
  ? backendImage
  : '${acr.properties.loginServer}/backend:latest'
var effectiveFrontendImage = !empty(frontendImage)
  ? frontendImage
  : '${acr.properties.loginServer}/frontend:latest'

// 1. User-Assigned Managed Identities (created before Container Apps so RBAC is attached up front)
resource uamiFrontend 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: uamiFrontendName
  location: location
}

resource uamiBackend 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: uamiBackendName
  location: location
}

// 2. Azure Container Registry (Basic, admin user disabled)
resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: acrName
  location: location
  sku: {
    name: 'Basic'
  }
  properties: {
    adminUserEnabled: false
  }
}

resource frontendAcrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, uamiFrontend.id, acrPullRoleId)
  scope: acr
  properties: {
    principalId: uamiFrontend.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: acrPullRoleId
  }
}

resource backendAcrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, uamiBackend.id, acrPullRoleId)
  scope: acr
  properties: {
    principalId: uamiBackend.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: acrPullRoleId
  }
}

// 3. Log Analytics Workspace & Workspace-Based Application Insights
resource logAnalytics 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: logAnalyticsName
  location: location
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: 30
  }
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: appInsightsName
  location: location
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: logAnalytics.id
  }
}

// 4. Private Blob Storage (Standard_LRS, passwordless Entra ID access only)
resource storageAccount 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageAccountName
  location: location
  sku: {
    name: 'Standard_LRS'
  }
  kind: 'StorageV2'
  properties: {
    accessTier: 'Hot'
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
  }
}

resource blobServices 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storageAccount
  name: 'default'
}

resource blobContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobServices
  name: blobContainerName
  properties: {
    publicAccess: 'None'
  }
}

resource backendBlobContributor 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storageAccount.id, uamiBackend.id, storageBlobDataContributorRoleId)
  scope: storageAccount
  properties: {
    principalId: uamiBackend.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: storageBlobDataContributorRoleId
  }
}

// 5. PostgreSQL Flexible Server (Standard_B1ms, Postgres 16, Azure Services firewall + mandatory TLS)
resource postgresServer 'Microsoft.DBforPostgreSQL/flexibleServers@2024-08-01' = {
  name: postgresServerName
  location: location
  sku: {
    name: 'Standard_B1ms'
    tier: 'Burstable'
  }
  properties: {
    version: '16'
    administratorLogin: postgresAdminUser
    administratorLoginPassword: postgresAdminPassword
    storage: {
      storageSizeGB: 32
    }
    backup: {
      backupRetentionDays: 7
      geoRedundantBackup: 'Disabled'
    }
    highAvailability: {
      mode: 'Disabled'
    }
  }
}

resource postgresFirewallAzureServices 'Microsoft.DBforPostgreSQL/flexibleServers/firewallRules@2024-08-01' = {
  parent: postgresServer
  name: 'AllowAllAzureServicesAndResourcesWithinAzureIps'
  properties: {
    startIpAddress: '0.0.0.0'
    endIpAddress: '0.0.0.0'
  }
}

resource postgresDatabase 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2024-08-01' = {
  parent: postgresServer
  name: postgresDbName
  properties: {
    charset: 'UTF8'
    collation: 'en_US.utf8'
  }
}

// 6. RBAC-Enabled Azure Key Vault & Application Secrets
resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: keyVaultName
  location: location
  properties: {
    tenantId: subscription().tenantId
    sku: {
      family: 'A'
      name: 'standard'
    }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 7
  }
}

resource backendKvSecretsUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(keyVault.id, uamiBackend.id, keyVaultSecretsUserRoleId)
  scope: keyVault
  properties: {
    principalId: uamiBackend.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: keyVaultSecretsUserRoleId
  }
}

resource kvSecretOpenAiKey 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: keyVault
  name: 'azure-openai-api-key'
  properties: {
    value: azureOpenAiApiKey
  }
}

resource kvSecretDatabaseUrl 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: keyVault
  name: 'database-url'
  properties: {
    value: 'postgresql+asyncpg://${uriComponent(postgresAdminUser)}:${uriComponent(postgresAdminPassword)}@${postgresServer.properties.fullyQualifiedDomainName}:5432/${postgresDbName}?ssl=require'
  }
  dependsOn: [
    postgresDatabase
  ]
}

resource kvSecretSessionSecret 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: keyVault
  name: 'session-secret'
  properties: {
    value: sessionSecret
  }
}

resource kvSecretSeedConsultantPassword 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: keyVault
  name: 'seed-consultant-password'
  properties: {
    value: seedConsultantPassword
  }
}

resource kvSecretSeedManagerPassword 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: keyVault
  name: 'seed-manager-password'
  properties: {
    value: seedManagerPassword
  }
}

// 7. Container Apps Environment (Standard Workload Profiles - Consumption; required for Key Vault secret refs)
resource containerAppsEnv 'Microsoft.App/managedEnvironments@2026-07-01' = {
  name: containerAppsEnvName
  location: location
  properties: {
    environmentMode: 'WorkloadProfiles'
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logAnalytics.properties.customerId
        sharedKey: logAnalytics.listKeys().primarySharedKey
      }
    }
    workloadProfiles: [
      {
        name: 'Consumption'
        workloadProfileType: 'Consumption'
      }
    ]
  }
}

// 8. Backend Container App (Internal Ingress Only, Fixed 1:1 Replica, 0.5 vCPU / 1 GiB)
resource backendApp 'Microsoft.App/containerApps@2024-03-01' = if (deployContainerApps) {
  name: backendAppName
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${uamiBackend.id}': {}
    }
  }
  properties: {
    managedEnvironmentId: containerAppsEnv.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: false
        targetPort: 8000
        transport: 'http'
        allowInsecure: false
      }
      registries: [
        {
          server: acr.properties.loginServer
          identity: uamiBackend.id
        }
      ]
      secrets: [
        {
          name: 'azure-openai-api-key'
          keyVaultUrl: kvSecretOpenAiKey.properties.secretUri
          identity: uamiBackend.id
        }
        {
          name: 'database-url'
          keyVaultUrl: kvSecretDatabaseUrl.properties.secretUri
          identity: uamiBackend.id
        }
        {
          name: 'session-secret'
          keyVaultUrl: kvSecretSessionSecret.properties.secretUri
          identity: uamiBackend.id
        }
        {
          name: 'seed-consultant-password'
          keyVaultUrl: kvSecretSeedConsultantPassword.properties.secretUri
          identity: uamiBackend.id
        }
        {
          name: 'seed-manager-password'
          keyVaultUrl: kvSecretSeedManagerPassword.properties.secretUri
          identity: uamiBackend.id
        }
        {
          name: 'appinsights-connection-string'
          value: appInsights.properties.ConnectionString
        }
      ]
    }
    template: {
      scale: {
        minReplicas: 1
        maxReplicas: 1
      }
      containers: [
        {
          name: 'backend'
          image: effectiveBackendImage
          resources: {
            cpu: json('0.5')
            memory: '1Gi'
          }
          env: [
            {
              name: 'DATABASE_URL'
              secretRef: 'database-url'
            }
            {
              name: 'AZURE_STORAGE_ACCOUNT_URL'
              value: storageAccount.properties.primaryEndpoints.blob
            }
            {
              name: 'AZURE_STORAGE_CONTAINER'
              value: blobContainerName
            }
            {
              name: 'AZURE_CLIENT_ID'
              value: uamiBackend.properties.clientId
            }
            {
              name: 'MOCK_AI'
              value: 'false'
            }
            {
              name: 'AI_PROFILE'
              value: 'azure'
            }
            {
              name: 'AZURE_OPENAI_ENDPOINT'
              value: azureOpenAiEndpoint
            }
            {
              name: 'AZURE_OPENAI_API_KEY'
              secretRef: 'azure-openai-api-key'
            }
            {
              name: 'AZURE_OPENAI_DEPLOYMENT'
              value: azureOpenAiDeployment
            }
            {
              name: 'OPENAI_TPM_LIMIT'
              value: string(openAiTpmLimit)
            }
            {
              name: 'SESSION_SECRET'
              secretRef: 'session-secret'
            }
            {
              name: 'SEED_CONSULTANT_PASSWORD'
              secretRef: 'seed-consultant-password'
            }
            {
              name: 'SEED_MANAGER_PASSWORD'
              secretRef: 'seed-manager-password'
            }
            {
              name: 'COOKIE_SECURE'
              value: 'true'
            }
            {
              name: 'APPLICATIONINSIGHTS_CONNECTION_STRING'
              secretRef: 'appinsights-connection-string'
            }
          ]
          probes: [
            {
              type: 'Startup'
              httpGet: {
                path: '/api/health'
                port: 8000
              }
              initialDelaySeconds: 5
              periodSeconds: 5
              failureThreshold: 12
              timeoutSeconds: 5
            }
            {
              type: 'Liveness'
              httpGet: {
                path: '/api/health'
                port: 8000
              }
              periodSeconds: 30
              failureThreshold: 3
              timeoutSeconds: 5
            }
          ]
        }
      ]
    }
  }
  dependsOn: [
    backendAcrPull
    backendKvSecretsUser
    backendBlobContributor
    blobContainer
    postgresFirewallAzureServices
    postgresDatabase
  ]
}

// 9. Frontend Container App (External HTTPS Ingress, Fixed 1:1 Replica, 0.25 vCPU / 0.5 GiB)
resource frontendApp 'Microsoft.App/containerApps@2024-03-01' = if (deployContainerApps) {
  name: frontendAppName
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${uamiFrontend.id}': {}
    }
  }
  properties: {
    managedEnvironmentId: containerAppsEnv.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 3000
        transport: 'http'
        allowInsecure: false
      }
      registries: [
        {
          server: acr.properties.loginServer
          identity: uamiFrontend.id
        }
      ]
    }
    template: {
      scale: {
        minReplicas: 1
        maxReplicas: 1
      }
      containers: [
        {
          name: 'frontend'
          image: effectiveFrontendImage
          resources: {
            cpu: json('0.25')
            memory: '0.5Gi'
          }
          env: [
            {
              name: 'BACKEND_URL'
              value: 'https://${backendApp.?properties.configuration.ingress.fqdn ?? ''}'
            }
            {
              name: 'HOSTNAME'
              value: '0.0.0.0'
            }
            {
              name: 'PORT'
              value: '3000'
            }
          ]
        }
      ]
    }
  }
  dependsOn: [
    frontendAcrPull
  ]
}

output acrName string = acr.name
output acrLoginServer string = acr.properties.loginServer
output keyVaultName string = keyVault.name
output storageAccountName string = storageAccount.name
output postgresServerFqdn string = postgresServer.properties.fullyQualifiedDomainName
output backendAppName string = backendAppName
output frontendAppName string = frontendAppName
output backendInternalFqdn string = deployContainerApps ? (backendApp.?properties.configuration.ingress.fqdn ?? '') : ''
output frontendPublicFqdn string = deployContainerApps ? (frontendApp.?properties.configuration.ingress.fqdn ?? '') : ''
