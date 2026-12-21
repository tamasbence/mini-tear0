# Masterless entry point: puppet apply --modulepath provisioning/modules provisioning/manifests/site.pp
# Per-host values come in as facts, e.g. FACTER_tier0_ingest_url=http://10.0.0.1:8000.
# Only core functions are used (no stdlib), so a bare OpenVox agent is enough.
node default {
  class { 'tier0daq':
    ingest_url       => $facts['tier0_ingest_url'].lest || { 'http://10.0.0.1:8000' },
    source_dir       => $facts['tier0_source_dir'].lest || { '/opt/src/mini-tier0' },
    rate             => Integer($facts['tier0_rate'].lest || { '100' }),
    fault_prob       => Float($facts['tier0_fault_prob'].lest || { '0.1' }),
    emulator_running => Boolean($facts['tier0_emulator_running'].lest || { 'false' }),
  }
}
