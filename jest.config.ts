import {Config} from '@jest/types';

const config: Config.InitialOptions = {
  testEnvironment: 'jsdom',
  rootDir: __dirname,
  setupFiles: ['<rootDir>/client/testSetup.js'],
  moduleDirectories: ['node_modules', '<rootDir>'],
  moduleNameMapper: {
    '\\.(png|svg)$': '<rootDir>/client/fileMock.js'
  },
  collectCoverage: true,
  collectCoverageFrom: [
    '**/*.ts',
    '**/*.tsx',
    '!**/*.test.ts',
    '!**/*.test.tsx',
    '!**/BUILD',
  ],
  coverageReporters: ['text']
};

export = config;
