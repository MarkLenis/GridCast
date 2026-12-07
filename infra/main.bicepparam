using 'main.bicep'

// Secrets and personal data never live in Git: they come from the environment.
param postgresAdminPassword = readEnvironmentVariable('GRIDCAST_PG_ADMIN_PASSWORD')

// Optional developer IP for direct psql access.
param postgresClientIp = readEnvironmentVariable('GRIDCAST_CLIENT_IP', '')

// Set GRIDCAST_DEPLOY_AKS=true for the Kubernetes stage only.
param deployAks = bool(readEnvironmentVariable('GRIDCAST_DEPLOY_AKS', 'false'))

// Free for 12 months on this subscription; Basic once that ends.
param registrySku = 'Standard'

// No budget is created while GRIDCAST_BUDGET_EMAIL is empty.
var budgetEmail = readEnvironmentVariable('GRIDCAST_BUDGET_EMAIL', '')
param budgetEmails = empty(budgetEmail) ? [] : [budgetEmail]
param budgetAmount = 30
param budgetStartDate = '2026-12-01'
