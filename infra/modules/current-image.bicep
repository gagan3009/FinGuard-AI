metadata name = 'Current container image'
metadata description = 'Reads the image that an existing container app is running, so that provisioning again does not reset it to the placeholder. It is a separate module because a container app that reads its own image through an existing reference depends on itself, and Azure Resource Manager rejects that. Compiles with az bicep build.'

@description('Name of the existing container app.')
param name string

resource existingApp 'Microsoft.App/containerApps@2025-01-01' existing = {
  name: name
}

output image string = existingApp.properties.template.containers[0].image
