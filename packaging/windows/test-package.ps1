# Install a throwaway signed copy only in the disposable Actions VM.
$ErrorActionPreference = 'Stop'
$package = Get-Item dist/*.msix
$copy = Join-Path $env:RUNNER_TEMP 'test.msix'
Copy-Item $package $copy
$family = 'NaterTaters.DictaDock_f0f6sqmdtqeer'
$publisher = 'CN=9F7A893F-C138-4D03-9971-5BE2D90CF96C'
$cert = New-SelfSignedCertificate -Type CodeSigningCert -Subject $publisher -CertStoreLocation Cert:\CurrentUser\My -KeyExportPolicy NonExportable
$public = Export-Certificate -Cert $cert -FilePath "$copy.cer"
$trusted = Import-Certificate -FilePath $public.FullName -CertStoreLocation Cert:\LocalMachine\TrustedPeople
try {
    $sign = Get-ChildItem 'C:\Program Files (x86)\Windows Kits\10\bin\10.*\x64\signtool.exe' |
        Sort-Object { [version]$_.Directory.Parent.Name } -Descending | Select-Object -First 1
    & $sign.FullName sign /fd SHA256 /sha1 $cert.Thumbprint $copy
    if ($LASTEXITCODE) { throw 'Test signing failed' }
    Add-AppxPackage -Path $copy
    $installed = Get-AppxPackage -Name NaterTaters.DictaDock
    if ($installed.PackageFamilyName -ne $family) { throw "Unexpected family: $($installed.PackageFamilyName)" }
    Write-Host "Installed $family $($installed.Version)"
    Start-Process explorer.exe "shell:AppsFolder\$family!DictaDock"
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 1
        $gui = Get-Process pythonw -ErrorAction SilentlyContinue | Where-Object {
            $_.Path -eq "$($installed.InstallLocation)\runtime\pythonw.exe" -and $_.MainWindowTitle -eq 'DictaDock'
        }
        if ($gui) { break }
    }
    if (!$gui) { throw 'Packaged window failed to open' }
    Write-Host "Opened $($gui.MainWindowTitle) from $($gui.Path)"
} finally {
    if ($installed) {
        Get-Process pythonw -ErrorAction SilentlyContinue | Where-Object {
            $_.Path -eq "$($installed.InstallLocation)\runtime\pythonw.exe"
        } | Stop-Process -Force
        Remove-AppxPackage $installed.PackageFullName
    }
    Remove-Item $trusted.PSPath
    Remove-Item $cert.PSPath
}
