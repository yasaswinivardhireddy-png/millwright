// Millwright on Azure: the API and the worker on App Service, the scheduled jobs in Azure Functions,
// Azure SQL Database, PostgreSQL and an Azure OpenAI model.
//   az deployment group create -g <group> -f azure/main.bicep -p image=<registry>/millwright:1.0
// Run `python -m millwright migrate` against the new databases once before the first start.

@description('Prefix for the names of all resources')
param name string = 'millwright-${uniqueString(resourceGroup().id)}'
param location string = resourceGroup().location
@description('Container image with the API and the worker')
param image string
@secure()
param sqlAdminPassword string
@secure()
param appPassword string
@secure()
param agentPassword string
@secure()
param postgresPassword string
@secure()
@minLength(32)
param jwtSecret string
@secure()
@minLength(16)
param deviceKey string

var databaseName = 'millwright'
var sqlServer = 'Server=${sql.properties.fullyQualifiedDomainName};Encrypt=yes'

resource sql 'Microsoft.Sql/servers@2023-08-01' = {
  name: '${name}-sql'
  location: location
  properties: {
    administratorLogin: 'millwright_admin'
    administratorLoginPassword: sqlAdminPassword
    minimalTlsVersion: '1.2'
  }

  resource database 'databases' = {
    name: databaseName
    location: location
    sku: { name: 'GP_S_Gen5_1' } // serverless: pauses when nobody uses it
    properties: { autoPauseDelay: 60 }
  }

  resource fromAzure 'firewallRules' = {
    name: 'AllowAzureServices'
    properties: { startIpAddress: '0.0.0.0', endIpAddress: '0.0.0.0' }
  }
}

resource postgres 'Microsoft.DBforPostgreSQL/flexibleServers@2024-08-01' = {
  name: '${name}-pg'
  location: location
  sku: { name: 'Standard_B1ms', tier: 'Burstable' }
  properties: {
    version: '17'
    administratorLogin: 'millwright_admin'
    administratorLoginPassword: postgresPassword
    storage: { storageSizeGB: 32 }
  }

  resource database 'databases' = { name: databaseName }

  resource fromAzure 'firewallRules' = {
    name: 'AllowAzureServices'
    properties: { startIpAddress: '0.0.0.0', endIpAddress: '0.0.0.0' }
  }

  resource extensions 'configurations' = {
    name: 'azure.extensions'
    properties: { value: 'PG_CRON', source: 'user-override' }
  }

  resource cronDatabase 'configurations' = {
    name: 'cron.database_name'
    properties: { value: databaseName, source: 'user-override' }
    dependsOn: [extensions]
  }
}

resource openai 'Microsoft.CognitiveServices/accounts@2024-10-01' = {
  name: '${name}-ai'
  location: location
  kind: 'OpenAI'
  sku: { name: 'S0' }
  properties: { customSubDomainName: '${name}-ai' }

  resource model 'deployments' = {
    name: 'planner'
    sku: { name: 'Standard', capacity: 50 }
    properties: { model: { format: 'OpenAI', name: 'gpt-4.1-mini' } }
  }
}

resource plan 'Microsoft.Web/serverfarms@2024-04-01' = {
  name: '${name}-plan'
  location: location
  kind: 'linux'
  sku: { name: 'B1' }
  properties: { reserved: true }
}

var settings = [
  { name: 'MILLWRIGHT_SQLSERVER', value: sqlServer }
  { name: 'MILLWRIGHT_APP_PASSWORD', value: appPassword }
  { name: 'MILLWRIGHT_AGENT_PASSWORD', value: agentPassword }
  { name: 'MILLWRIGHT_POSTGRES', value: 'postgresql://millwright_admin:${uriComponent(postgresPassword)}@${postgres.properties.fullyQualifiedDomainName}/${databaseName}?sslmode=require' }
  { name: 'MILLWRIGHT_JWT_SECRET', value: jwtSecret }
  { name: 'MILLWRIGHT_DEVICE_KEY', value: deviceKey }
  { name: 'MILLWRIGHT_MODEL', value: openai::model.name }
  { name: 'MILLWRIGHT_MODEL_URL', value: '${openai.properties.endpoint}openai/v1/' }
  { name: 'MILLWRIGHT_MODEL_KEY', value: openai.listKeys().key1 }
  { name: 'WEBSITES_PORT', value: '8000' }
]

resource apps 'Microsoft.Web/sites@2024-04-01' = [for app in ['api', 'worker']: {
  name: '${name}-${app}'
  location: location
  kind: 'app,linux,container'
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    siteConfig: {
      linuxFxVersion: 'DOCKER|${image}'
      appCommandLine: app == 'api' ? 'python -m millwright api --host 0.0.0.0' : 'python -m millwright worker'
      alwaysOn: true
      healthCheckPath: app == 'api' ? '/healthz' : null
      minTlsVersion: '1.2'
      appSettings: settings
    }
  }
}]

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: take(replace('${name}fn', '-', ''), 24)
  location: location
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  properties: { minimumTlsVersion: 'TLS1_2', allowBlobPublicAccess: false }
}

// Azure SQL Database has no SQL Server Agent, so timers in Azure Functions run the scheduled procedures.
resource jobs 'Microsoft.Web/sites@2024-04-01' = {
  name: '${name}-jobs'
  location: location
  kind: 'functionapp,linux'
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    siteConfig: {
      linuxFxVersion: 'PYTHON|3.12'
      alwaysOn: true
      minTlsVersion: '1.2'
      appSettings: [
        { name: 'AzureWebJobsStorage', value: 'DefaultEndpointsProtocol=https;AccountName=${storage.name};AccountKey=${storage.listKeys().keys[0].value};EndpointSuffix=${environment().suffixes.storage}' }
        { name: 'FUNCTIONS_EXTENSION_VERSION', value: '~4' }
        { name: 'FUNCTIONS_WORKER_RUNTIME', value: 'python' }
        { name: 'MILLWRIGHT_JOBS_SQLSERVER', value: '${sqlServer};Database=${databaseName};Uid=${databaseName}_app;Pwd=${appPassword}' }
      ]
    }
  }
}

output console string = 'https://${apps[0].properties.defaultHostName}'
