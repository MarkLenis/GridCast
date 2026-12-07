// Container registry; AKS pulls through its kubelet identity, CI pushes through OIDC.
param location string
param name string
param tags object
@allowed(['Basic', 'Standard'])
param sku string

resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: name
  location: location
  tags: tags
  sku: { name: sku }
  properties: {
    adminUserEnabled: false
  }
}

output id string = registry.id
output name string = registry.name
output loginServer string = registry.properties.loginServer
