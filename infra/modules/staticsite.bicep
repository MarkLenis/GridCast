// Public site on Azure Static Web Apps (Free): static pages plus a managed function
// that proxies /api/* to the AKS API. Deployed by the `site` workflow with the
// deployment token; no link to the GitHub repository.
param location string
param name string
param tags object

resource site 'Microsoft.Web/staticSites@2024-04-01' = {
  name: name
  location: location
  tags: tags
  sku: {
    name: 'Free'
    tier: 'Free'
  }
  properties: {
    allowConfigFileUpdates: true
    stagingEnvironmentPolicy: 'Disabled'
  }
}

output name string = site.name
output hostname string = site.properties.defaultHostname
