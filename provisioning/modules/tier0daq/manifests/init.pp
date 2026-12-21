# @summary DAQ host: builds the toy-detector emulator from the mounted source and runs it
#   with an uploader that ships finished lumi-block files to the Tier-0 ingest API.
#
# @param ingest_url        Base URL of the ingest API (reachable from the VM).
# @param source_dir        Repository mounted into the VM (emulator source, truth pool, detector.yaml).
# @param rate              Events per second.
# @param seed              Random seed of the emulator.
# @param fault_prob        Probability of a detector fault per lumi block.
# @param faults            Fault types to draw from.
# @param noise_scale       Detector noise multiplier (event-size knob).
# @param events_per_lb     Events per lumi block.
# @param lbs_per_run       Lumi blocks per run.
# @param first_run         First run number.
# @param emulator_running  Start the emulator now (`make demo` starts it explicitly).
# @param sent_max_age_min  Minutes a shipped file is kept in sent/ before the cleanup timer removes it.
class tier0daq (
  String  $ingest_url,
  String  $source_dir       = '/opt/src/mini-tier0',
  Integer $rate             = 100,
  Integer $seed             = 1,
  Float   $fault_prob       = 0.1,
  String  $faults           = 'dead_region,calo_scale,noise_burst,misalignment',
  Float   $noise_scale      = 1.0,
  Integer $events_per_lb    = 2000,
  Integer $lbs_per_run      = 20,
  Integer $first_run        = 1,
  Boolean $emulator_running = false,
  Integer $sent_max_age_min = 60,
) {
  $prefix = '/opt/daq'
  $binary = "${prefix}/bin/daq-emulator"

  package { ['build-essential', 'cmake', 'curl']:
    ensure => installed,
  }

  group { 'daq':
    ensure => present,
  }
  user { 'daq':
    ensure     => present,
    gid        => 'daq',
    home       => '/var/daq',
    shell      => '/usr/sbin/nologin',
    managehome => false,
    require    => Group['daq'],
  }

  file { [$prefix, "${prefix}/bin", "${prefix}/build"]:
    ensure => directory,
    owner  => 'root',
    group  => 'root',
    mode   => '0755',
  }
  file { ['/var/daq', '/var/daq/outbox', '/var/daq/sent', '/var/daq/truth']:
    ensure  => directory,
    owner   => 'daq',
    group   => 'daq',
    mode    => '0755',
    require => User['daq'],
  }
  file { '/etc/daq':
    ensure => directory,
    mode   => '0755',
  }

  # Out-of-source build: nothing is written into the mounted repository. Tests are not
  # built in the VM (they need GoogleTest from the network and run on the host / in CI).
  exec { 'build-daq-emulator':
    command => "cmake -S ${source_dir}/daq_emulator -B ${prefix}/build -DCMAKE_BUILD_TYPE=Release -DDAQ_BUILD_TESTS=OFF && cmake --build ${prefix}/build -j 2 && install -m 0755 ${prefix}/build/daq-emulator ${binary}",
    path    => ['/usr/bin', '/bin', '/usr/local/bin'],
    creates => $binary,
    timeout => 1800,
    require => [Package['build-essential', 'cmake'], File["${prefix}/build", "${prefix}/bin"]],
  }

  file { '/etc/daq/emulator.conf':
    ensure  => file,
    mode    => '0644',
    content => epp('tier0daq/emulator.conf.epp', {
      'source_dir'    => $source_dir,
      'rate'          => $rate,
      'seed'          => $seed,
      'fault_prob'    => $fault_prob,
      'faults'        => $faults,
      'noise_scale'   => $noise_scale,
      'events_per_lb' => $events_per_lb,
      'lbs_per_run'   => $lbs_per_run,
      'first_run'     => $first_run,
    }),
    notify  => Service['daq-emulator'],
  }

  file { '/etc/daq/uploader.env':
    ensure  => file,
    mode    => '0644',
    content => "INGEST_URL=${ingest_url}\nOUTBOX=/var/daq/outbox\nSENT=/var/daq/sent\n",
    notify  => Service['daq-uploader'],
  }

  file { "${prefix}/bin/daq-uploader":
    ensure => file,
    mode   => '0755',
    source => 'puppet:///modules/tier0daq/daq-uploader.sh',
    notify => Service['daq-uploader'],
  }

  $units = {
    'daq-emulator.service' => epp('tier0daq/daq-emulator.service.epp', { 'binary' => $binary }),
    'daq-uploader.service' => epp('tier0daq/daq-uploader.service.epp', { 'uploader' => "${prefix}/bin/daq-uploader" }),
    'daq-cleanup.service'  => epp('tier0daq/daq-cleanup.service.epp', { 'max_age_min' => $sent_max_age_min }),
    'daq-cleanup.timer'    => epp('tier0daq/daq-cleanup.timer.epp'),
  }
  $units.each |String $unit, String $content| {
    file { "/etc/systemd/system/${unit}":
      ensure  => file,
      mode    => '0644',
      content => $content,
      notify  => Exec['systemd-daemon-reload'],
    }
  }
  exec { 'systemd-daemon-reload':
    command     => 'systemctl daemon-reload',
    path        => ['/usr/bin', '/bin'],
    refreshonly => true,
  }

  service { 'daq-emulator':
    ensure  => $emulator_running,
    enable  => false,
    require => [Exec['build-daq-emulator', 'systemd-daemon-reload'], File['/var/daq/outbox', '/var/daq/truth']],
  }
  service { 'daq-uploader':
    ensure  => running,
    enable  => true,
    require => [Exec['systemd-daemon-reload'], Package['curl'], File['/var/daq/outbox', '/var/daq/sent']],
  }
  service { 'daq-cleanup.timer':
    ensure  => running,
    enable  => true,
    require => Exec['systemd-daemon-reload'],
  }
}
